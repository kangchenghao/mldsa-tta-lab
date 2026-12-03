`timescale 1ns/1ps
`default_nettype none
module word_tb;
`include "inv256.svh"
    localparam integer Q = 8380417;
    integer x;
    reg [63:0] expected;
    reg [22:0] actual;
    initial begin
        for (x = 0; x < Q; x = x + 1) begin
            expected = (x * 64'd8347681) % Q;
            actual = normalize_256(x[22:0]);
            if (actual !== expected[22:0])
                $fatal(1, "inverse scale mismatch x=%0d got=%0d want=%0d", x, actual, expected);
        end
        $display("WORD_PASS residues=%0d", x);
        $finish;
    end
endmodule
`default_nettype wire
