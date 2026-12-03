// Four simultaneous transport slots. Each moves a 9-bit value from a literal
// or a register to an operand/trigger socket or to any local register.
// RF reads observe values before this bundle; writes commit together.
module tta_control(
    input wire clk, reset, start, batch4,
    input wire [2:0] ready,
    input wire cfg_we, input wire [7:0] cfg_addr, input wire [76:0] cfg_word,
    output wire [2:0] issue,
    output wire x_inv, output wire [1:0] x_job, output wire [2:0] x_poly,
    output wire [1:0] m_job, output wire [2:0] m_row, m_col,
    output wire [1:0] s_job, output wire [2:0] s_row,
    output reg done
);
    reg [76:0] control_store [0:255];
    reg [8:0] rf [0:3];
    reg active;
    reg [7:0] pc;
    reg [15:0] delay_count;
    wire launch = start && !active;
    wire [7:0] address = launch ? (batch4 ? 8'd64 : 8'd0) : pc;
    wire [76:0] instruction = control_store[address];
    always @(posedge clk)
        if (cfg_we) control_store[cfg_addr] <= cfg_word;

    reg [7:0] destinations;
    reg [8:0] payload [0:7];
    reg invalid;
    reg [14:0] move_word;
    reg [2:0] src, dst;
    reg [8:0] value;
    integer lane;
    always @* begin
        destinations = 0;
        invalid = 0;
        for (lane=0; lane<8; lane=lane+1) payload[lane] = 0;
        for (lane=0; lane<4; lane=lane+1) begin
            move_word = instruction[15*lane +: 15];
            src = move_word[14:12];
            dst = move_word[11:9];
            case (src)
                0: value = move_word[8:0];
                1: value = rf[0];
                2: value = rf[1];
                3: value = rf[2];
                4: value = rf[3];
                default: value = 0;
            endcase
            if (dst != 0) begin
                if (src > 4 || destinations[dst]) invalid = 1;
                destinations[dst] = 1;
                payload[dst] = value;
            end
        end
    end
    wire valid = !reset && (launch || (active && delay_count==0));
    wire accept = valid && !invalid && ((destinations[3:1] & ~ready)==0);
    assign issue = accept ? destinations[3:1] : 0;
    assign {x_inv,x_job,x_poly} = payload[1][8:3];
    assign {m_job,m_row,m_col} = payload[2][7:0];
    assign {s_job,s_row} = payload[3][7:3];
    integer index;
    always @(posedge clk) begin
        if (reset) begin
            active <= 0;
            pc <= 0;
            done <= 0;
            delay_count <= 0;
            for (index=0; index<4; index=index+1) rf[index] <= 0;
        end else begin
            if (launch) begin
                pc <= address;
                active <= 1;
                done <= 0;
                delay_count <= 0;
            end
            if (accept) begin
                for (index=0; index<4; index=index+1)
                    if (destinations[index+4]) rf[index] <= payload[index+4];
                pc <= address + 1'b1;
                delay_count <= instruction[75:60];
                active <= !instruction[76];
                done <= instruction[76];
            end else if (active && delay_count != 0) begin
                delay_count <= delay_count - 1'b1;
            end
        end
    end
endmodule
