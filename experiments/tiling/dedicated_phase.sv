// Synthesis-ready fixed baseline for the four ordered launches of one 8x7 product.
// Compiled instead of rtl/dedicated.sv only for the reordered-row experiment.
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
    reg [1:0] phase;
    reg [17:0] timeline;
    reg running, last_bundle;
    reg [2:0] mask;
    wire enabled = !reset && (running || start);
    wire accepted = enabled && ((mask & ~ready) == 0);
    assign issue = accepted ? mask : 3'b0;

    always @* begin
        mask=0; last_bundle=0;
        x_inv=0; x_job=0; x_poly=0; m_job=0; m_row=0; m_col=0; s_job=0; s_row=0;
        case ({phase,timeline})
`include "tile_phases.svh"
            default: ;
        endcase
    end

    always @(posedge clk) begin
        if (reset) begin
            phase<=0; timeline<=0; running<=0; done<=0;
        end else if (accepted) begin
            done<=last_bundle;
            running<=!last_bundle;
            if (last_bundle) begin
                timeline<=0;
                phase<=phase+1'b1;
            end else begin
                timeline<=timeline+1'b1;
            end
        end
    end
endmodule
