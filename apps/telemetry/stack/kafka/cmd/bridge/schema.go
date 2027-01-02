package main

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"slices"

	artemis "github.com/LonghornRacingElectric/lhre/apps/telemetry/stack/kafka/proto/artemis"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/reflect/protoreflect"
)

func artemisSeedData() *artemis.ArtemisSensorData {
	data := &artemis.ArtemisSensorData{}
	message := data.ProtoReflect()
	fields := message.Descriptor().Fields()
	for index := 0; index < fields.Len(); index++ {
		field := fields.Get(index)
		if field.Kind() == protoreflect.MessageKind {
			message.Mutable(field)
		}
	}
	return data
}

func schemaFields(message protoreflect.Message) map[string]interface{} {
	output := make(map[string]interface{})
	fields := message.Descriptor().Fields()
	for index := 0; index < fields.Len(); index++ {
		field := fields.Get(index)
		value := message.Get(field)
		if field.Kind() == protoreflect.MessageKind {
			if message.Has(field) {
				for name, child := range schemaFields(value.Message()) {
					output[name] = child
				}
			}
		} else if field.IsList() {
			values := []interface{}{}
			list := value.List()
			for element := 0; element < list.Len(); element++ {
				values = append(values, list.Get(element).Interface())
			}
			output[string(field.Name())] = values
		} else {
			output[string(field.Name())] = value.Interface()
		}
	}
	return output
}

// The authority computes this allowlist from the previously deployed contract.
type previousSchema struct {
	ID     string             `json:"schema_id"`
	Fields map[string][]int32 `json:"fields"`
}

func loadPreviousSchema(value string) (*previousSchema, error) {
	if value == "" || value == "null" {
		return nil, nil
	}
	var previous previousSchema
	if err := json.Unmarshal([]byte(value), &previous); err != nil {
		return nil, err
	}
	_, err := hex.DecodeString(previous.ID)
	if err != nil || len(previous.ID) != 64 || len(previous.Fields) == 0 {
		return nil, fmt.Errorf("expected an Artemis schema fingerprint and field allowlist")
	}
	return &previous, nil
}

func (p *previousSchema) validate(payload []byte) error {
	var batch artemis.TelemetryBatch
	if err := proto.Unmarshal(payload, &batch); err != nil {
		return err
	}
	for _, update := range batch.Updates {
		if update.Values == nil {
			return fmt.Errorf("missing Artemis values")
		}
		root := update.Values.ProtoReflect()
		for _, path := range update.UpdatedFields {
			allowed, ok := p.Fields[fmt.Sprintf("%d.%d", path.Group, path.Field)]
			group := root.Descriptor().Fields().ByNumber(protoreflect.FieldNumber(path.Group))
			if !ok || group == nil || group.Message() == nil || !root.Has(group) {
				return fmt.Errorf("field is outside the previous Artemis schema")
			}
			source := root.Get(group).Message()
			field := source.Descriptor().Fields().ByNumber(protoreflect.FieldNumber(path.Field))
			if field == nil {
				return fmt.Errorf("previous Artemis field is missing from the deployed schema")
			}
			if field.Kind() != protoreflect.EnumKind {
				continue
			}
			if field.IsList() {
				list := source.Get(field).List()
				for index := 0; index < list.Len(); index++ {
					if !slices.Contains(allowed, int32(list.Get(index).Enum())) {
						return fmt.Errorf("unknown value in previous Artemis enum")
					}
				}
			} else if !slices.Contains(allowed, int32(source.Get(field).Enum())) {
				return fmt.Errorf("unknown value in previous Artemis enum")
			}
		}
	}
	return nil
}
