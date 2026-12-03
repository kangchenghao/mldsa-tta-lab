`timescale 1ns/1ps
`default_nettype none
// Standalone II=1 test. The independent reference uses an exact wide product
// and Verilog remainder, which do not appear together in the production unit.
module test_arithmetic;
    localparam integer Q = 8380417;
    localparam integer CORNERS = 18;
    reg clk = 0;
    always #5 clk = !clk;
    reg [22:0] a, b;
    wire [22:0] actual;
    mldsa_mul_reduce dut(.clk(clk), .a(a), .b(b), .result(actual));
    reg [22:0] edge_values [0:CORNERS-1];
    reg [22:0] expected [0:6];
    reg [31:0] random_state = 32'h65abc001;
    integer sent = 0, checked = 0, i, j;

    function automatic [31:0] next_random(input [31:0] seed);
        reg [31:0] v;
        begin
            v = seed ^ (seed << 13);
            v = v ^ (v >> 17);
            next_random = v ^ (v << 5);
        end
    endfunction

    task automatic drive(input [22:0] x, y, input bit has_input);
        reg [45:0] independent_product;
        begin
            @(negedge clk);
            a = x;
            b = y;
            if (has_input) begin
                independent_product = x * y;
                expected[sent % 7] = independent_product % Q;
                sent = sent + 1;
            end
            @(posedge clk);
            #1;
            if (sent - checked >= 7 || !has_input) begin
                if (actual !== expected[checked % 7] || actual >= Q)
                    $fatal(1, "product %0d got %0d expected %0d",
                           checked, actual, expected[checked % 7]);
                checked = checked + 1;
            end
        end
    endtask

    initial begin
        edge_values[0]=0; edge_values[1]=1; edge_values[2]=2;
        edge_values[3]=4095; edge_values[4]=4096;
        edge_values[5]=8190; edge_values[6]=8191; edge_values[7]=8192; edge_values[8]=8193;
        edge_values[9]=(Q-1)/2; edge_values[10]=(Q+1)/2; edge_values[11]=8347681;
        edge_values[12]=Q-8192; edge_values[13]=Q-8191; edge_values[14]=Q-3;
        edge_values[15]=Q-2; edge_values[16]=Q-1; edge_values[17]=1753;
        for (i=0; i<CORNERS; i=i+1)
            for (j=0; j<CORNERS; j=j+1)
                drive(edge_values[i], edge_values[j], 1);
        for (i=0; i<65536; i=i+1) begin: random_test
            reg [22:0] x, y;
            random_state = next_random(random_state);
            x = random_state % Q;
            random_state = next_random(random_state);
            y = random_state % Q;
            drive(x, y, 1);
        end
        repeat (6) drive(0, 0, 0);
        if (sent != checked) $fatal(1, "did not drain last products");
        $display("PASS II=1 folded multiply, %0d full-rate canonical products checked", checked);
        $finish;
    end
endmodule
`default_nettype wire
