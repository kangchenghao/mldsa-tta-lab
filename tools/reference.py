"""Rebuild the six numerical fixtures from public seeds and polynomial arithmetic."""

import argparse
import hashlib
from pathlib import Path
import struct


ROOT = Path(__file__).resolve().parents[1]
Q, N, ZETA = 8380417, 256, 1753
ROWS, COLUMNS = 6, 5


def matrix_entry(seed, row, column):
    """Sample 256 NTT-domain coefficients from SHAKE128(rho || column || row)."""
    shake = hashlib.shake_128(seed.to_bytes(32, "little") + bytes([column, row]))
    accepted = []
    consumed = 0
    while len(accepted) < N:
        # SHAKE.digest returns a prefix, so consume each full rate block once.
        block = shake.digest(consumed + 168)[consumed:]
        consumed += len(block)
        for offset in range(0, len(block), 3):
            word = int.from_bytes(block[offset:offset + 3], "little") & 0x7fffff
            if word < Q:
                accepted.append(word)
    return accepted[:N]


def input_vector(job):
    label = b"public-ML-DSA-65-matrix-test-v1" + job.to_bytes(4, "little")
    data = hashlib.shake_256(label).digest(COLUMNS * N * 4)
    words = [(1 << 19) - (w & ((1 << 20) - 1)) for w, in struct.iter_unpack("<I", data)]
    return [words[i:i + N] for i in range(0, len(words), N)]


def inverse_weights():
    # Each NTT-domain entry is the polynomial evaluated at an odd 512th
    # root. Recover coefficient k by summing evaluations times root**(-k)/256.
    rev = [int(f"{i:08b}"[::-1], 2) for i in range(N)]
    inv_roots = [pow(ZETA, -(2 * i + 1), Q) for i in rev]
    return [[pow(root, k, Q) for root in inv_roots] for k in range(N)]


def coefficients(evaluations, weights):
    inv_n = pow(N, -1, Q)
    return [sum(a * b for a, b in zip(row, evaluations)) * inv_n % Q for row in weights]


def schoolbook(row, inputs):
    # Compute five polynomial products in ordinary integers. Each term of
    # degree >= 256 wraps around with a change of sign because X**256 = -1.
    product = [0] * (2 * N)
    for a, y in zip(row, inputs, strict=True):
        for i, a_i in enumerate(a):
            for j, y_j in enumerate(y):
                product[i + j] += a_i * y_j
    return [(product[i] - product[i + N]) % Q for i in range(N)]


def images():
    weights = inverse_weights()
    inputs = [input_vector(j) for j in range(4)]
    yield "zetas.hex", [pow(ZETA, int(f"{i:08b}"[::-1], 2), Q) for i in range(N)]
    yield "y.hex", [w % Q for job in inputs for poly in job for w in poly]
    for seed in (0, 1):
        matrix = [[matrix_entry(seed, r, c) for c in range(COLUMNS)] for r in range(ROWS)]
        yield f"matrix-{seed}.hex", [w for row in matrix for poly in row for w in poly]
        rows = [[coefficients(poly, weights) for poly in row] for row in matrix]
        yield f"expected-{seed}.hex", [w for job in inputs for row in rows for w in schoolbook(row, job)]


def reference(write_to=None):
    if write_to is not None:
        write_to.mkdir(parents=True, exist_ok=True)
    for name, expected in images():
        if write_to is not None:
            (write_to / name).write_bytes("".join(f"{w:06x}\n" for w in expected).encode("ascii"))
            continue
        stored = [int(line, 16) for line in (ROOT / "vectors" / name).read_text().splitlines()]
        if len(expected) != len(stored):
            raise ValueError(f"{name}: expected {len(expected)} words, found {len(stored)}")
        for index, (want, got) in enumerate(zip(expected, stored)):
            if got != want:
                raise ValueError(f"{name}[{index}]: expected {want:06x}, found {got:06x}")
    print("Reference: 2 matrices, 4 inputs, 48 schoolbook result polynomials (12,288 coefficients).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-to", type=Path, metavar="DIRECTORY",
                        help="emit numerical images in this directory; default compares checked-in files")
    reference(parser.parse_args().write_to)
