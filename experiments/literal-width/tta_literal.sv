// Restricted format used by the literal-width experiment.
// Each lane contains {destination[1:0], immediate[8:0]}. Destinations 1–3
// issue an engine command and destination 0 is idle. Delay and end are unchanged.
module tta_literal #(
    parameter integer LANES = 1,
    parameter integer WORD_BITS = 17 + 11*LANES
) (
    input wire clk, reset, start, batch4, cfg_we,
    input wire [7:0] cfg_addr,
    input wire [WORD_BITS-1:0] cfg_word,
    input wire [2:0] ready,
    output wire [2:0] issue,
    output wire x_inv,
    output wire [1:0] x_job, m_job, s_job,
    output wire [2:0] x_poly, m_row, m_col, s_row,
    output wire done
);
    wire [76:0] expanded;
    assign expanded[76:60] = cfg_word[WORD_BITS-1 -: 17];
    for (genvar lane=0; lane<4; lane=lane+1) begin: move
        if (lane < LANES) begin: active
            assign expanded[15*lane +: 15] = {4'b0000, cfg_word[11*lane +: 11]};
        end else begin: idle
            assign expanded[15*lane +: 15] = 15'b0;
        end
    end
    tta_control control(
        .clk(clk), .reset(reset), .start(start), .batch4(batch4),
        .cfg_we(cfg_we), .cfg_addr(cfg_addr), .cfg_word(expanded), .ready(ready),
        .issue(issue), .x_inv(x_inv), .x_job(x_job), .x_poly(x_poly),
        .m_job(m_job), .m_row(m_row), .m_col(m_col), .s_job(s_job), .s_row(s_row), .done(done)
    );
endmodule
