// Resident-operand ML-DSA-65 matrix product. Select only the controller.
module mldsa_accel #(parameter PROGRAMMABLE=1)(
    input wire clk, reset, start, batch4,
    input wire cfg_we, input wire [7:0] cfg_addr, input wire [76:0] cfg_word,
    input wire load_valid, input wire [1:0] load_kind,
    input wire [12:0] load_addr, input wire [22:0] load_data, output wire load_ready,
    output wire out_valid, output wire [1:0] out_job, output wire [2:0] out_row,
    output wire [7:0] out_index, output wire [31:0] out_data,
    input wire out_read_en, input wire [12:0] out_read_addr,
    output wire [22:0] out_read_data,
    output wire complete
);
    wire [2:0] issue, ready;
    wire x_inv, x_done, m_done, s_done, ctrl_done;
    wire [1:0] x_job, m_job, s_job;
    wire [2:0] x_poly, m_row, m_col, s_row;
    generate if (PROGRAMMABLE) begin: programmable_side
        tta_control ctl(.clk(clk),.reset(reset),.start(start),.batch4(batch4),
            .cfg_we(cfg_we),.cfg_addr(cfg_addr),.cfg_word(cfg_word),.ready(ready),
            .issue(issue),.x_inv(x_inv),.x_job(x_job),.x_poly(x_poly),
            .m_job(m_job),.m_row(m_row),.m_col(m_col),.s_job(s_job),.s_row(s_row),
            .done(ctrl_done));
    end else begin: dedicated_side
        dedicated ctl(.clk(clk),.reset(reset),.start(start),.batch4(batch4),
            .ready(ready),.issue(issue),.x_inv(x_inv),.x_job(x_job),.x_poly(x_poly),
            .m_job(m_job),.m_row(m_row),.m_col(m_col),.s_job(s_job),.s_row(s_row),
            .done(ctrl_done));
    end endgenerate
    mldsa_datapath dp(.clk(clk),.rst(reset),.load_valid(load_valid),.load_kind(load_kind),
        .load_addr(load_addr),.load_data(load_data),.load_ready(load_ready),
        .xf_start(issue[0]),.xf_inverse(x_inv),.xf_job(x_job),.xf_poly(x_poly),
        .xf_ready(ready[0]),.xf_done(x_done),.mac_start(issue[1]),.mac_job(m_job),
        .mac_row(m_row),.mac_col(m_col),.mac_ready(ready[1]),.mac_done(m_done),
        .st_start(issue[2]),.st_job(s_job),.st_row(s_row),.st_ready(ready[2]),
        .st_done(s_done),.out_valid(out_valid),.out_job(out_job),.out_row(out_row),
        .out_index(out_index),.out_data(out_data),.out_read_en(out_read_en),
        .out_read_addr(out_read_addr),.out_read_data(out_read_data));
    // Last command accepted and all engines have drained.
    assign complete = ctrl_done && (&ready) && !reset;
endmodule
