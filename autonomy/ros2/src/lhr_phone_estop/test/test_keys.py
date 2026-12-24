"""Public keys, signatures and the key list."""

from estop_bench import Key
from lhr_phone_estop.keys import parse_key_list, PublicKey
import pytest

ANA, BEN = Key('ana'), Key('ben')
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def test_a_key_list_with_comments():
    text = f'# phones of the team\nana {ANA.public.hex()}  # iPhone\n\n ben\t{BEN.public.hex()}\n'
    assert parse_key_list(text) == {'ana': ANA.public, 'ben': BEN.public}
    assert parse_key_list('# nobody\n') == {}


@pytest.mark.parametrize('line, message', [
    ('ana', 'line 2'),
    (f'ana {ANA.public.hex()} extra', 'line 2'),
    ('ana zz', 'line 2'),
    (f'ana {ANA.public.hex()[:-2]}', '65 bytes'),
    (f'ana 02{ANA.public.hex()[2:66]}', '65 bytes'),
    (f'ana 05{ANA.public.hex()[2:]}', '65 bytes'),
    ('ana 04' + '11' * 64, 'line 2'),  # not a point of P-256
    (f'ben {ANA.public.hex()}', 'twice'),
    (f'ana {BEN.public.hex()}\nana {ANA.public.hex()}', 'twice'),
    (f'ana.b {ANA.public.hex()}', 'letters'),
    (f'seventeen-letters {ANA.public.hex()}', 'letters'),
    (f'\u00e4na {ANA.public.hex()}', 'letters'),
])
def test_a_bad_line_is_refused_and_named(line, message):
    with pytest.raises(ValueError, match=message):
        parse_key_list(f'ben {BEN.public.hex()}\n{line}\n' if 'BEN' not in line
                       else line)


def test_the_same_key_under_two_names_is_refused():
    with pytest.raises(ValueError, match='line 2.*twice'):
        parse_key_list(f'ana {ANA.public.hex()}\nana2 {ANA.public.hex()}')


def test_a_signature_needs_the_key_the_data_and_the_length():
    key = PublicKey(ANA.public)
    signature = ANA.sign(b'data')
    assert key.verify(signature, b'data')
    assert not key.verify(signature, b'date')
    assert not PublicKey(BEN.public).verify(signature, b'data')
    for wrong in (b'', signature[:-1], signature + b'\0', bytes(64), b'\xff' * 64):
        assert not key.verify(wrong, b'data')
    for bit in range(0, 512, 37):
        flipped = bytearray(signature)
        flipped[bit // 8] ^= 1 << bit % 8
        assert not key.verify(bytes(flipped), b'data')


def test_both_forms_of_s_are_correct():
    signature = ANA.sign(b'data')
    other = N - int.from_bytes(signature[32:], 'big')
    assert PublicKey(ANA.public).verify(signature[:32] + other.to_bytes(32, 'big'), b'data')
