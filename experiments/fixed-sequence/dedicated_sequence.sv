// Static packet table with an event index and a countdown between accepted
// events. The alternative module name binds the unchanged accelerator parent.
`ifdef MLDSA_SEQUENCE_AS_DEDICATED
module dedicated(
`else
module dedicated_sequence(
`endif
    input wire clk, reset, start, batch4,
    input wire [2:0] ready,
    output wire [2:0] issue,
    output wire x_inv, output wire [1:0] x_job, output wire [2:0] x_poly,
    output wire [1:0] m_job, output wire [2:0] m_row, m_col,
    output wire [1:0] s_job, output wire [2:0] s_row,
    output reg done
);
`include "sequence_table.svh"
    reg running, saved_batch;
    reg [PC_BITS-1:0] pc;
    reg [GAP_BITS-1:0] gap_left;
    wire use_batch4 = running ? saved_batch : batch4;
    wire [GAP_BITS-1:0] gap_after;
    wire last;
    wire [2:0] mask;
    // An idle parent still sees the descriptors of the selected first packet.
    // A blocked packet exposes its own descriptors; a gap drives zeros.
    wire [WORD_BITS-1:0] word = gap_left == 0 ? lookup({use_batch4,pc}) : 0;
    assign {last,gap_after,mask,x_inv,x_job,x_poly,m_job,m_row,m_col,s_job,s_row} = word;
    wire enabled = !reset && (running || start);
    wire accepted = enabled && (mask & ~ready) == 0;
    assign issue = accepted ? mask : 3'b0;

    always @(posedge clk) begin
        if (reset) begin
            running <= 0;
            saved_batch <= 0;
            pc <= 0;
            gap_left <= 0;
            done <= 0;
        end else if (enabled) begin
            if (!running) saved_batch <= batch4;
            if (accepted && last) begin
                running <= 0;
                pc <= 0;
                gap_left <= 0;
                done <= 1;
            end else begin
                running <= 1;
                done <= 0;
                if (gap_left != 0) gap_left <= gap_left - 1'b1;
                else if (accepted) begin
                    pc <= pc + 1'b1;
                    gap_left <= gap_after;
                end
            end
        end
    end
endmodule
