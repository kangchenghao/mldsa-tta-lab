// Fixed controller for 1 or 4 products using the same preexpanded 6x5 matrix.
// The schedule decodes a time counter straight to engine inputs. The included
// case items are constants with no instruction input or runtime program store.
module dedicated(
    input wire clk, reset, start, batch4,
    input wire [2:0] ready,
    output wire [2:0] issue,
    output reg x_inv,
    output reg [1:0] x_job,
    output reg [2:0] x_poly,
    output reg [1:0] m_job,
    output reg [2:0] m_row, m_col,
    output reg [1:0] s_job,
    output reg [2:0] s_row,
    output reg done
);
    reg running, saved_batch;
    reg [17:0] timeline;
    reg [2:0] mask;
    reg last_bundle;
    wire enabled = !reset && (running || start);
    wire use_batch4 = running ? saved_batch : batch4;
    wire accepted = enabled && (mask & ~ready) == 0;
    assign issue = accepted ? mask : 3'b0;

    always @* begin
        mask = 0;
        last_bundle = 0;
        x_inv = 0;
        x_job = 0;
        x_poly = 0;
        m_job = 0;
        m_row = 0;
        m_col = 0;
        s_job = 0;
        s_row = 0;
        case ({use_batch4, timeline})
`include "dedicated_table.svh"
            default: ;
        endcase
    end

    always @(posedge clk) begin
        if (reset) begin
            running <= 0;
            saved_batch <= 0;
            timeline <= 0;
            done <= 0;
        end else if (enabled) begin
            if (!running) saved_batch <= batch4;
            if (accepted && last_bundle) begin
                running <= 0;
                timeline <= 0;
                done <= 1;
            end else begin
                running <= 1;
                done <= 0;
                if (accepted) timeline <= timeline + 1'b1;
            end
        end
    end
endmodule
