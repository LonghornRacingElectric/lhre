"""Run both fixture versions through the production telemetry artifact rule."""

load("@aspect_bazel_lib//lib:run_binary.bzl", "run_binary")
load("//lib/codegen/telemetry:telemetry_artifact.bzl", "telemetry_artifact")

def schema_fixture(name, spec):
    for kind, filename in {
        "proto": "can_packets.proto",
        "json": "can.json",
        "sql": "orion_db_init.sql",
        "orm": "orion_models.py",
        "prisma": "orion.prisma",
        "contract": "schema_contract.json",
    }.items():
        telemetry_artifact(
            name = name + "_" + kind,
            testonly = True,
            spec = spec,
            kind = kind,
            out = name + "/" + filename,
            common_sql = "//apps/telemetry/stack/ingest:common_schema.sql" if kind in ("sql", "prisma") else None,
        )
    run_binary(
        name = name + "_descriptor",
        testonly = True,
        srcs = [":" + name + "_proto"],
        outs = [name + "/schema_descriptor.pb"],
        args = ["--descriptor_set_out=$@", "--proto_path=$(@D)", "$(location :%s_proto)" % name],
        tool = "//tools/protoc",
    )
    native.filegroup(
        name = name + "_artifacts",
        testonly = True,
        srcs = [":" + name + "_" + kind for kind in ["proto", "json", "sql", "orm", "prisma", "contract", "descriptor"]],
    )
