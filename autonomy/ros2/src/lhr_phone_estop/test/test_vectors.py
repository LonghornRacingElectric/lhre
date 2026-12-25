"""The code and vectors/v1.json agree. The iOS app and the BEVO port check the same file."""

import json
from pathlib import Path

from lhr_phone_estop.checker import Checker, Config
from lhr_phone_estop.keys import parse_key_list, phone_id, PublicKey
from lhr_phone_estop.packets import (
    BadPacket, Car, Kind, Mission, parse_phone, parse_status, PhonePacket, Reason, Refusal,
    Relay, State, StatusPacket)
import pytest

VECTORS = json.loads(
    (Path(__file__).parents[1] / 'vectors' / 'v1.json').read_text(encoding='ascii'))
KEYS = {key['name']: bytes.fromhex(key['public']) for key in VECTORS['keys']}
A = KEYS['rfc6979']

# Straight from the RFCs, not from the file.
RFC6979_X = '60fed4ba255a9d31c961eb74c6356d68c049b8923b61fa6ce669622e60f29fb6'
RFC6979_Y = '7903fe1008b8bc99a41ae9e95628bc64f2f1b20c2d7e9f5177a3c294d4462299'
RFC6979_R = 'efd48b2aacb6a8fd1140dd9cd45e81d69d2c877b56aaf991c34d0ea84eaf3716'
RFC6979_S = 'f7cb1c942d657c41d436c7a1b6e29f65f3e900dbb9aff4064dc4ab2f843acda8'
RFC5903_X = 'dad0b65394221cf9b051e1feca5787d098dfe637fc90b9ef945d0c3772581180'
RFC5903_Y = '5271a0461cdb8252d61f1c456fa3e59ab1f45b33accf5f58389e0577b8990bb3'


def _ids(rows):
    return [row['name'] for row in rows]


def test_the_keys_are_the_published_ones():
    assert KEYS == {'rfc6979': bytes.fromhex('04' + RFC6979_X + RFC6979_Y),
                    'rfc5903': bytes.fromhex('04' + RFC5903_X + RFC5903_Y)}
    for key in VECTORS['keys']:
        assert phone_id(bytes.fromhex(key['public'])).hex() == key['phone_id']


def test_the_first_signature_is_the_answer_in_the_rfc():
    assert VECTORS['signature_checks'][0]['signature'] == RFC6979_R + RFC6979_S


@pytest.mark.parametrize('name', KEYS)
def test_a_key_list_refuses_the_published_keys(name):
    with pytest.raises(ValueError, match='published test key'):
        parse_key_list(f'gray {KEYS[name].hex()}')


@pytest.mark.parametrize('row', VECTORS['signature_checks'],
                         ids=_ids(VECTORS['signature_checks']))
def test_signatures(row):
    assert PublicKey(A).verify(bytes.fromhex(row['signature']), b'sample') is row['correct']


@pytest.mark.parametrize('row', VECTORS['phone_packets'], ids=_ids(VECTORS['phone_packets']))
def test_phone_packets(row):
    data = bytes.fromhex(row['bytes'])
    packet, signature = parse_phone(data)
    assert packet == PhonePacket(
        Kind[row['kind']], bytes.fromhex(row['phone_id']), row['session'], row['seq'],
        row['epoch'], row['action'], bytes.fromhex(row['challenge']), row['phone_ms'],
        row['hold_ms'])
    assert packet.signed_bytes() + signature == data
    assert PublicKey(A).verify(signature, data[:48])


@pytest.mark.parametrize('row', VECTORS['dropped_packets'],
                         ids=_ids(VECTORS['dropped_packets']))
def test_dropped_packets(row):
    checker = Checker({'rfc6979': A}, Config(1000), 0, bytes)
    epoch = checker.poll(0).epoch
    assert checker.handle(bytes.fromhex(row['bytes']), 'vectors', 0) is None
    assert checker.poll(0).epoch == epoch
    dropped = checker.records[-1]
    assert (dropped['event'], dropped['bad']) == ('dropped', row['reason'])


@pytest.mark.parametrize('row', VECTORS['status_packets'], ids=_ids(VECTORS['status_packets']))
def test_status_packets(row):
    status = StatusPacket(
        State[row['state']], Reason[row['reason']], bytes.fromhex(row['phone_id']),
        row['session'], row['seq'], row['epoch'], row['max_age_ms'],
        bytes.fromhex(row['challenge']), Refusal[row['refusal']], row['flags'], row['age_ms'],
        Car(Mission[row['mission']], row['fault'], row['orin_age_ms'], Relay[row['relay']]),
        row['stop_count'], row['state_by'])
    assert status.to_bytes().hex() == row['bytes']
    assert parse_status(bytes.fromhex(row['bytes'])) == status


def test_the_transcript():
    transcript = VECTORS['transcript']
    config = transcript['config']
    numbers = iter(transcript['random'])

    def random_bytes(count):
        data = bytes.fromhex(next(numbers))
        assert len(data) == count
        return data

    checker = Checker(
        KEYS, Config(config['max_age_ms'], config['settle_ms'], config['go_ms'],
                     config['ready_ms']),
        config['start_ns'], random_bytes)
    for step in transcript['steps']:
        checker.car = Car(mission=Mission[step['mission']], relay=Relay[step['relay']])
        if step['packet'] is not None:
            reply = checker.handle(bytes.fromhex(step['packet']), 'vectors', step['t_ns'])
            assert (reply.hex() if reply else None) == step['reply'], step['note']
            assert parse_status(reply).refusal.name == step['refusal'], step['note']
        decision = checker.poll(step['t_ns'])
        assert (decision.feed, decision.go, decision.state.name, decision.reason.name,
                decision.epoch) == (step['feed'], step['go'], step['state'], step['reason'],
                                    step['epoch']), step['note']
    assert next(numbers, None) is None


def test_the_transcript_visits_every_state_and_reason():
    steps = VECTORS['transcript']['steps']
    assert {step['state'] for step in steps} == {state.name for state in State}
    assert {step['reason'] for step in steps} == {reason.name for reason in Reason}


def test_the_file_has_both_new_codes_of_a_car_that_drives():
    refused = [step for step in VECTORS['transcript']['steps'] if step['refusal'] == 'DRIVING']
    assert [step['mission'] for step in refused] == ['DRIVING', 'UNKNOWN']
    assert {row['refusal'] for row in VECTORS['status_packets']} >= {'DRIVING'}
    assert {row['reason'] for row in VECTORS['status_packets']} >= {'NO_GO'}


@pytest.mark.parametrize('refusal, state, relay, code', [
    ('RELAY_CLOSED', 'STOPPED', 'CLOSED', '09'), ('RELAY_OPEN', 'ARMED', 'OPEN', '0a')])
def test_the_file_has_the_codes_of_a_relay_that_disagrees(refusal, state, relay, code):
    row = {row['refusal']: row for row in VECTORS['status_packets']}[refusal]
    assert (row['state'], row['relay'], row['bytes'][60:62]) == (state, relay, code)


@pytest.mark.parametrize('reason, relay, code', [
    ('RELAY_OPENED', 'OPEN', '06'), ('GO_UNUSED', 'CLOSED', '07'), ('RELEASED', 'OPEN', '08')])
def test_the_file_has_the_codes_of_a_feed_that_ended(reason, relay, code):
    row = {row['reason']: row for row in VECTORS['status_packets']}[reason]
    assert (row['state'], row['relay'], row['bytes'][14:16]) == ('STOPPED', relay, code)


def test_a_bad_packet_raises_only_badpacket():
    for data in (b'', b'LHRE', bytes(64), bytes(112), b'\xff' * 64, b'\xff' * 112):
        for parse in (parse_phone, parse_status):
            with pytest.raises(BadPacket):
                parse(data)
