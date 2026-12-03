`timescale 1ns/1ps
`default_nettype none
// A synchronous host for the timing experiment. All interface transfers share clk.
// During the idle phase, each high load_valid or cfg_we submits one word per
// edge. Pulse start on a separate edge when load_ready is high. Requests are
// ignored while reset is asserted. A new load/start phase opens on completion.
module mldsa_parent #(parameter PROGRAMMABLE=1)(
    input wire clk, reset, start, batch4,
    input wire cfg_we, input wire [7:0] cfg_addr, input wire [76:0] cfg_word,
    input wire load_valid, input wire [1:0] load_kind,
    input wire [12:0] load_addr, input wire [22:0] load_data,
    output reg load_ready,
    output reg out_valid, output reg [1:0] out_job, output reg [2:0] out_row,
    output reg [7:0] out_index, output reg [31:0] out_data,
    input wire out_read_en, input wire [12:0] out_read_addr,
    output reg out_read_valid, output reg [22:0] out_read_data,
    output reg complete
);
    reg reset_q, start_q, batch4_q, load_valid_q, out_read_en_q;
    reg [1:0] load_kind_q;
    reg [22:0] load_data_q;
    (* DONT_TOUCH = "TRUE" *) reg [12:0] load_addr_q, out_read_addr_q;
    wire [7:0] core_cfg_addr;
    wire [76:0] core_cfg_word;
    wire core_cfg_we;
    generate if (PROGRAMMABLE) begin: configuration
        (* DONT_TOUCH = "TRUE" *) reg [7:0] cfg_addr_q;
        reg [76:0] cfg_word_q;
        reg cfg_we_q;
        always @(posedge clk) begin
            cfg_addr_q <= cfg_addr;
            cfg_word_q <= cfg_word;
            cfg_we_q <= !reset && load_ready && cfg_we;
        end
        assign core_cfg_addr = cfg_addr_q;
        assign core_cfg_word = cfg_word_q;
        assign core_cfg_we = cfg_we_q;
    end else begin: fixed_configuration
        assign core_cfg_addr = 8'b0;
        assign core_cfg_word = 77'b0;
        assign core_cfg_we = 1'b0;
    end endgenerate

    wire core_load_ready, core_valid, core_complete;
    wire [1:0] core_job;
    wire [2:0] core_row;
    wire [7:0] core_index;
    wire [31:0] core_data;
    wire [22:0] core_read_data;
    wire launch = start && load_ready && !load_valid && !(PROGRAMMABLE && cfg_we);
    reg read_pending;

    always @(posedge clk) begin
        reset_q <= reset;
        start_q <= !reset && launch;
        batch4_q <= batch4;
        load_valid_q <= !reset && load_ready && load_valid;
        load_kind_q <= load_kind;
        load_addr_q <= load_addr;
        load_data_q <= load_data;
        out_read_en_q <= !reset && out_read_en;
        out_read_addr_q <= out_read_addr;
        if (reset) load_ready <= 0;
        else if (reset_q) load_ready <= 1;
        else if (launch) load_ready <= 0;
        // core_complete may still reflect the previous job at the launch edge.
        else if (!start_q && core_complete) load_ready <= 1;

        out_valid <= !reset && !reset_q && core_valid;
        out_job <= core_job;
        out_row <= core_row;
        out_index <= core_index;
        out_data <= core_data;
        complete <= !reset && !reset_q && !launch && !start_q && core_complete;
        // A read request at edge N reaches the RAM at N+1. The registered
        // read data and its matching validity arrive at the host at N+2.
        read_pending <= !reset && !reset_q && out_read_en_q;
        out_read_valid <= !reset && !reset_q && read_pending;
        out_read_data <= core_read_data;
    end

    (* KEEP_HIERARCHY = "yes" *) mldsa_accel #(.PROGRAMMABLE(PROGRAMMABLE)) core(
        .clk(clk), .reset(reset_q), .start(start_q), .batch4(batch4_q),
        .cfg_we(core_cfg_we), .cfg_addr(core_cfg_addr), .cfg_word(core_cfg_word),
        .load_valid(load_valid_q), .load_kind(load_kind_q),
        .load_addr(load_addr_q), .load_data(load_data_q), .load_ready(core_load_ready),
        .out_valid(core_valid), .out_job(core_job), .out_row(core_row),
        .out_index(core_index), .out_data(core_data), .complete(core_complete),
        .out_read_en(out_read_en_q), .out_read_addr(out_read_addr_q), .out_read_data(core_read_data)
    );
endmodule
`default_nettype wire
