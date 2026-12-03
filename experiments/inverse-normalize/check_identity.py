"""Check division by 256 in Z_q over all canonical ML-DSA coefficients."""

Q = 8_380_417


def check_identity():
    inv = pow(256, -1, Q)
    assert inv == 8_347_681 and Q == 256 * ((1 << 15) - (1 << 5)) + 1
    missing_carry = always_carry = maximum = 0
    for x in range(Q):
        high, low = divmod(x, 256)
        t = (-low) & 255
        difference = (t << 15) - (t << 5)
        got = high + difference + int(low != 0)
        expected = (x * inv) % Q
        if got != expected or not (0 <= got < Q and 0 <= difference < 2**23):
            raise ValueError(f"Incorrect identity or width at {x}")
        maximum = max(maximum, got)
        missing_carry += high + difference != expected
        always_carry += high + difference + 1 != expected
    if (maximum, missing_carry, always_carry) != (Q - 1, 8_347_680, 32_737):
        raise ValueError("Unexpected range or negative-control population")
    return {"canonical_residues": Q, "inverse_256": inv, "maximum_result": maximum,
            "wrong_without_carry": missing_carry, "wrong_with_unconditional_carry": always_carry}


if __name__ == "__main__":
    for key, value in check_identity().items():
        print(f"{key} {value}")
