`timescale 1ns/1ps
module literal_width_tb #(parameter integer LANES=1);
    localparam integer WIDTH = 17+11*LANES;
    reg clk=0, reset=1, start=0, batch4=0, cfg_we=0;
    reg [7:0] cfg_addr=0;
    reg [76:0] full_word=0, full_image[0:255];
    reg [WIDTH-1:0] cfg_word=0, image[0:255];
    reg [2:0] ready=7;
    wire [22:0] full_pins, narrow_pins, native_pins;
    reg [31:0] random_bits=32'hd521ac72;
    integer i, j, completed, checks=0;
    always #5 clk=~clk;
    tta_control full(
        .clk(clk),.reset(reset),.start(start),.batch4(batch4),.cfg_we(cfg_we),
        .cfg_addr(cfg_addr),.cfg_word(full_word),.ready(ready),
        .issue(full_pins[22:20]),.x_inv(full_pins[19]),.x_job(full_pins[18:17]),.x_poly(full_pins[16:14]),
        .m_job(full_pins[13:12]),.m_row(full_pins[11:9]),.m_col(full_pins[8:6]),
        .s_job(full_pins[5:4]),.s_row(full_pins[3:1]),.done(full_pins[0])
    );
    tta_literal #(.LANES(LANES)) narrow(
        .clk(clk),.reset(reset),.start(start),.batch4(batch4),.cfg_we(cfg_we),
        .cfg_addr(cfg_addr),.cfg_word(cfg_word),.ready(ready),
        .issue(narrow_pins[22:20]),.x_inv(narrow_pins[19]),.x_job(narrow_pins[18:17]),.x_poly(narrow_pins[16:14]),
        .m_job(narrow_pins[13:12]),.m_row(narrow_pins[11:9]),.m_col(narrow_pins[8:6]),
        .s_job(narrow_pins[5:4]),.s_row(narrow_pins[3:1]),.done(narrow_pins[0])
    );
    tta_literal_native native(
        .clk(clk),.reset(reset),.start(start),.batch4(batch4),.cfg_we(cfg_we),
        .cfg_addr(cfg_addr),.cfg_word(cfg_word),.ready(ready),
        .issue(native_pins[22:20]),.x_inv(native_pins[19]),.x_job(native_pins[18:17]),.x_poly(native_pins[16:14]),
        .m_job(native_pins[13:12]),.m_row(native_pins[11:9]),.m_col(native_pins[8:6]),
        .s_job(native_pins[5:4]),.s_row(native_pins[3:1]),.done(native_pins[0])
    );
    task sample;
        begin
            @(posedge clk);
            if ((^full_pins)===1'bx || full_pins!==narrow_pins || full_pins!==native_pins)
                $fatal(1,"literal lane restriction changed outputs at edge %0d",checks);
            checks=checks+1;
            if (full_pins[22:20]!=0) completed=completed+1;
            @(negedge clk);
        end
    endtask
    initial begin
        $readmemh("literal.hex",image);
        $readmemh("expanded.hex",full_image);
        repeat (2) @(negedge clk);
        cfg_we=1;
        for (i=0;i<256;i=i+1) begin
            cfg_addr=i; cfg_word=image[i]; full_word=full_image[i];
            @(negedge clk);
        end
        cfg_we=0; reset=0;
        for (j=0;j<2;j=j+1) begin
            batch4=j; completed=0; start=1; ready=0;
            // Start with every engine stalled, then let binary readiness vary.
            sample();
            start=0;
            // done is sticky while idle and may still describe the preceding call
            // in the reset-free idle cycle before start was accepted.
            while (full_pins[0]!==1'b1 || completed==0) begin
                random_bits = {random_bits[30:0],random_bits[31]^random_bits[21]^random_bits[1]^random_bits[0]};
                ready=random_bits[2:0];
                sample();
                if (checks>160000) $fatal(1,"literal controller did not finish");
            end
            $display("LITERAL_DONE jobs=%0d packets=%0d",j ? 4 : 1,completed);
        end
        $display("LITERAL_PASS lanes=%0d checks=%0d",LANES,checks);
        $finish;
    end
endmodule
