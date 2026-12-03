`timescale 1ns/1ps
`default_nettype none
// Coefficient-level warm ML-DSA-65 matrix product. No arithmetic is delegated
// to the testbench. Each polynomial is a separate 256-word synchronous bank.
module mldsa_datapath (
    input wire clk, rst,
    // Region-relative word addresses. kind 0: A, 1: y, 2: public twiddles.
    input wire load_valid,
    input wire [1:0] load_kind,
    input wire [12:0] load_addr,
    input wire [22:0] load_data,
    output wire load_ready,
    input wire xf_start, xf_inverse,
    input wire [1:0] xf_job,
    input wire [2:0] xf_poly,
    output wire xf_ready,
    output reg xf_done,
    input wire mac_start,
    input wire [1:0] mac_job,
    input wire [2:0] mac_row, mac_col,
    output wire mac_ready,
    output reg mac_done,
    input wire st_start,
    input wire [1:0] st_job,
    input wire [2:0] st_row,
    output wire st_ready,
    output reg st_done,
    output reg out_valid,
    output reg [1:0] out_job,
    output reg [2:0] out_row,
    output reg [7:0] out_index,
    output reg [31:0] out_data,
    input wire out_read_en,
    input wire [12:0] out_read_addr,
    output reg [22:0] out_read_data
);
    localparam [22:0] Q = 23'd8380417, INVERSE_256 = 23'd8347681;

    function automatic [22:0] add_mod(input [22:0] a, b);
        reg [23:0] sum;
        begin
            sum = {1'b0, a} + {1'b0, b};
            add_mod = sum >= Q ? sum - Q : sum;
        end
    endfunction

    function automatic [22:0] sub_mod(input [22:0] a, b);
        begin
            sub_mod = a >= b ? a - b : (Q - b) + a;
        end
    endfunction

    // One accepted load commits on the next edge. Keep the register boundary
    // between package inputs and BRAM WADDR/WDATA, including during synthesis.
    (* DONT_TOUCH = "TRUE" *) reg [12:0] load_address_q;
    (* DONT_TOUCH = "TRUE" *) reg [22:0] load_data_q;
    (* DONT_TOUCH = "TRUE" *) reg [1:0] load_kind_q;
    (* DONT_TOUCH = "TRUE" *) reg load_pending;
    (* ram_style = "block" *) reg [22:0] matrix [0:7679];
    reg [22:0] twiddles [0:255];
    (* ram_style = "block" *) reg [22:0] output_words [0:6143];

    reg x_busy, x_reading, x_inverse, x_scale, x_src_scratch;
    reg [4:0] x_bank;
    reg [2:0] x_round;
    reg [7:0] x_step, x_half, x_base, x_offset, x_twiddle_index;
    reg [22:0] x_twiddle_q;
    reg m_busy, m_reading, m_first;
    reg [4:0] m_y_bank, m_acc_bank, m_matrix_bank;
    reg [7:0] m_index;
    reg [22:0] m_matrix_q;
    reg s_busy, s_reading, s_valid_q;
    reg [4:0] s_bank;
    reg [1:0] s_job;
    reg [2:0] s_row;
    reg [7:0] s_index, s_index_q;
    assign load_ready = !rst && !x_busy && !m_busy && !s_busy;
    wire load_accept = load_valid && load_ready;
    assign xf_ready = !rst && !load_valid && !x_busy;
    assign mac_ready = !rst && !load_valid && !m_busy;
    assign st_ready = !rst && !load_valid && !s_busy;

    always @(posedge clk) begin
        load_pending <= load_accept;
        if (load_accept) begin
            load_kind_q <= load_kind;
            load_address_q <= load_addr;
            load_data_q <= load_data;
        end
        if (load_pending && load_kind_q == 0) matrix[load_address_q] <= load_data_q;
        if (load_pending && load_kind_q == 2) twiddles[load_address_q[7:0]] <= load_data_q;
        if (!rst && out_read_en) out_read_data <= output_words[out_read_addr];
    end

    // A transform stage uses the two ports of its source for fresh butterflies
    // and the two ports of the other bank for results nine edges behind them.
    // Eight stages return to the original bank. Every outstanding write drains
    // before the next stage changes direction. Scaling uses one port each way.
    wire x_issue = !rst && x_reading;
    wire m_issue = !rst && m_reading;
    wire s_issue = !rst && s_reading;
    wire [7:0] x_low_addr = x_scale ? x_step : x_base + x_offset;
    wire [7:0] x_high_addr = x_low_addr + x_half;
    wire x_final_issue = x_step == (x_scale ? 8'd255 : 8'd127);
    localparam integer WRITE_TAP = 8;
    reg [WRITE_TAP:0] x_valid, x_final, m_valid;
    reg [7:0] x_low_pipe [0:WRITE_TAP], x_high_pipe [0:WRITE_TAP], m_index_pipe [0:WRITE_TAP];
    reg [22:0] x_side [2:WRITE_TAP], m_side [2:WRITE_TAP];
    wire x_write = !rst && x_valid[WRITE_TAP];
    wire m_write = !rst && m_valid[WRITE_TAP];

    wire [22:0] y_q0 [0:19], y_q1 [0:19];
    wire [22:0] acc_q0 [0:23], acc_q1 [0:23];
    wire [22:0] scratch_lo, scratch_hi;
    wire [22:0] x_lo = x_src_scratch ? scratch_lo : x_inverse ? acc_q0[x_bank] : y_q0[x_bank];
    wire [22:0] x_hi = x_src_scratch ? scratch_hi : x_inverse ? acc_q1[x_bank] : y_q1[x_bank];

    // For the inverse, zeta*(hi-lo) equals (-zeta)*(lo-hi) modulo Q.
    // Register selected bank outputs before the inverse subtraction. The next
    // register boundary separates that subtraction from the DSP inputs.
    reg [22:0] x_lo_q, x_hi_q, x_factor_q, m_a_q, m_y_q, m_previous_q;
    always @(posedge clk) begin
        x_lo_q <= x_lo;
        x_hi_q <= x_hi;
        x_factor_q <= x_scale ? INVERSE_256 : x_twiddle_q;
        m_a_q <= m_matrix_q;
        m_y_q <= y_q0[m_y_bank];
        m_previous_q <= acc_q0[m_acc_bank];
    end
    wire [22:0] x_operand = x_scale ? x_lo_q : x_inverse ? sub_mod(x_hi_q, x_lo_q) : x_hi_q;
    wire [22:0] x_product, m_product;
    mldsa_mul_reduce x_multiplier(.clk(clk), .a(x_factor_q), .b(x_operand), .result(x_product));
    mldsa_mul_reduce m_multiplier(.clk(clk), .a(m_a_q), .b(m_y_q), .result(m_product));
    wire [22:0] x_result0 = x_scale ? x_product : x_inverse ? x_side[WRITE_TAP] : add_mod(x_side[WRITE_TAP], x_product);
    wire [22:0] x_result1 = x_inverse ? x_product : sub_mod(x_side[WRITE_TAP], x_product);
    wire [22:0] m_result = m_first ? m_product : add_mod(m_side[WRITE_TAP], m_product);

    integer k;
    always @(posedge clk) begin
        if (rst) begin
            x_valid <= 0;
            x_final <= 0;
            m_valid <= 0;
        end else begin
            x_valid <= {x_valid[WRITE_TAP-1:0], x_issue};
            x_final <= {x_final[WRITE_TAP-1:0], x_issue && x_final_issue};
            m_valid <= {m_valid[WRITE_TAP-1:0], m_issue};
        end
        x_low_pipe[0] <= x_low_addr;
        x_high_pipe[0] <= x_high_addr;
        m_index_pipe[0] <= m_index;
        for (k = 1; k <= WRITE_TAP; k = k + 1) begin
            x_low_pipe[k] <= x_low_pipe[k-1];
            x_high_pipe[k] <= x_high_pipe[k-1];
            m_index_pipe[k] <= m_index_pipe[k-1];
        end
        x_side[2] <= x_inverse && !x_scale ? add_mod(x_lo_q, x_hi_q) : x_lo_q;
        m_side[2] <= m_previous_q;
        for (k = 3; k <= WRITE_TAP; k = k + 1) begin
            x_side[k] <= x_side[k-1];
            m_side[k] <= m_side[k-1];
        end
        if (x_issue && !x_scale) x_twiddle_q <= twiddles[x_twiddle_index];
        if (m_issue) m_matrix_q <= matrix[{m_matrix_bank, m_index}];
    end

    wire x_read_original = x_issue && !x_src_scratch;
    wire x_write_original = x_write && (x_src_scratch || x_scale);
    wire x_read_scratch = x_issue && x_src_scratch;
    wire x_write_scratch = x_write && !x_src_scratch && !x_scale;
    polynomial_ram scratch(
        .clk(clk), .en_a(x_read_scratch || x_write_scratch), .we_a(x_write_scratch),
        .addr_a(x_read_scratch ? x_low_addr : x_low_pipe[WRITE_TAP]), .d_a(x_result0), .q_a(scratch_lo),
        .en_b(x_read_scratch || x_write_scratch), .we_b(x_write_scratch),
        .addr_b(x_read_scratch ? x_high_addr : x_high_pipe[WRITE_TAP]), .d_b(x_result1), .q_b(scratch_hi)
    );

    genvar bank;
    generate for (bank = 0; bank < 20; bank = bank + 1) begin: y_banks
        wire loading = load_pending && load_kind_q == 1 && load_address_q[12:8] == bank;
        wire xr = x_read_original && !x_inverse && x_bank == bank;
        wire xw = x_write_original && !x_inverse && x_bank == bank;
        wire mr = m_issue && m_y_bank == bank;
        wire [7:0] addr_a = loading ? load_address_q[7:0] : mr ? m_index : xr ? x_low_addr : x_low_pipe[WRITE_TAP];
        polynomial_ram words(
            .clk(clk), .en_a(loading || xr || xw || mr), .we_a(loading || xw),
            .addr_a(addr_a), .d_a(loading ? load_data_q : x_result0), .q_a(y_q0[bank]),
            .en_b(xr || xw), .we_b(xw), .addr_b(xr ? x_high_addr : x_high_pipe[WRITE_TAP]),
            .d_b(x_result1), .q_b(y_q1[bank])
        );
    end
    for (bank = 0; bank < 24; bank = bank + 1) begin: acc_banks
        wire xr = x_read_original && x_inverse && x_bank == bank;
        wire xw = x_write_original && x_inverse && x_bank == bank;
        wire mr = m_issue && !m_first && m_acc_bank == bank;
        wire mw = m_write && m_acc_bank == bank;
        wire sr = s_issue && s_bank == bank;
        wire write_a = xw && !x_scale;
        wire read_b = xr && !x_scale;
        wire [7:0] addr_a = xr ? x_low_addr : write_a ? x_low_pipe[WRITE_TAP] : mr ? m_index : s_index;
        wire [7:0] addr_b = read_b ? x_high_addr : mw ? m_index_pipe[WRITE_TAP] :
                            x_scale ? x_low_pipe[WRITE_TAP] : x_high_pipe[WRITE_TAP];
        polynomial_ram words(
            .clk(clk), .en_a(xr || write_a || mr || sr), .we_a(write_a),
            .addr_a(addr_a), .d_a(x_result0), .q_a(acc_q0[bank]),
            .en_b(read_b || xw || mw), .we_b(xw || mw), .addr_b(addr_b),
            .d_b(mw ? m_result : x_scale ? x_result0 : x_result1), .q_b(acc_q1[bank])
        );
    end endgenerate

    always @(posedge clk) begin
        xf_done <= 0;
        if (rst) begin
            x_busy <= 0;
            x_reading <= 0;
        end else if (xf_ready && xf_start) begin
            x_busy <= 1;
            x_reading <= 1;
            x_inverse <= xf_inverse;
            x_bank <= xf_inverse ? xf_job * 6 + xf_poly : xf_job * 5 + xf_poly;
            x_scale <= 0;
            x_src_scratch <= 0;
            x_round <= 0;
            x_step <= 0;
            x_half <= xf_inverse ? 1 : 128;
            x_base <= 0;
            x_offset <= 0;
            x_twiddle_index <= xf_inverse ? 255 : 1;
        end else begin
            if (x_issue) begin
                x_step <= x_step + 1'b1;
                if (x_final_issue) x_reading <= 0;
                if (!x_scale) begin
                    if (x_offset == x_half - 1'b1) begin
                        x_offset <= 0;
                        x_base <= x_base + (x_half << 1);
                        x_twiddle_index <= x_inverse ? x_twiddle_index - 1'b1 : x_twiddle_index + 1'b1;
                    end else x_offset <= x_offset + 1'b1;
                end
            end
            if (x_write && x_final[WRITE_TAP]) begin
                if (x_scale || (x_round == 7 && !x_inverse)) begin
                    x_busy <= 0;
                    xf_done <= 1;
                end else begin
                    x_reading <= 1;
                    x_step <= 0;
                    x_base <= 0;
                    x_offset <= 0;
                    x_src_scratch <= !x_src_scratch;
                    if (x_round == 7) x_scale <= 1;
                    else begin
                        x_round <= x_round + 1'b1;
                        x_half <= x_inverse ? x_half << 1 : x_half >> 1;
                    end
                end
            end
        end
    end

    always @(posedge clk) begin
        mac_done <= 0;
        if (rst) begin
            m_busy <= 0;
            m_reading <= 0;
        end else if (mac_ready && mac_start) begin
            m_busy <= 1;
            m_reading <= 1;
            m_index <= 0;
            m_y_bank <= mac_job * 5 + mac_col;
            m_acc_bank <= mac_job * 6 + mac_row;
            m_matrix_bank <= mac_row * 5 + mac_col;
            m_first <= mac_col == 0;
        end else begin
            if (m_issue) begin
                m_index <= m_index + 1'b1;
                if (m_index == 255) m_reading <= 0;
            end
            if (m_write && m_index_pipe[WRITE_TAP] == 255) begin
                m_busy <= 0;
                mac_done <= 1;
            end
        end
    end

    always @(posedge clk) begin
        st_done <= 0;
        out_valid <= 0;
        if (rst) begin
            s_busy <= 0;
            s_reading <= 0;
            s_valid_q <= 0;
        end else begin
            s_valid_q <= s_issue;
            if (st_ready && st_start) begin
                s_busy <= 1;
                s_reading <= 1;
                s_index <= 0;
                s_job <= st_job;
                s_row <= st_row;
                s_bank <= st_job * 6 + st_row;
            end
            if (s_issue) begin
                s_index_q <= s_index;
                s_index <= s_index + 1'b1;
                if (s_index == 255) s_reading <= 0;
            end
            if (s_valid_q) begin
                output_words[{s_bank, s_index_q}] <= acc_q0[s_bank];
                out_valid <= 1;
                out_job <= s_job;
                out_row <= s_row;
                out_index <= s_index_q;
                out_data <= {9'd0, acc_q0[s_bank]};
                if (s_index_q == 255) begin
                    s_busy <= 0;
                    st_done <= 1;
                end
            end
        end
    end

`ifndef SYNTHESIS
    always @(posedge clk) if (!rst) begin
        if (load_accept && (load_kind == 3 ||
            (load_kind == 0 && load_addr >= 7680) ||
            (load_kind == 1 && load_addr >= 5120) ||
            (load_kind == 2 && load_addr >= 256) || load_data >= Q))
            $fatal(1, "invalid region, address or coefficient on load port");
        if (out_read_en && out_read_addr >= 6144)
            $fatal(1, "output read address out of range");
        if (xf_start && xf_ready && xf_poly >= (xf_inverse ? 6 : 5))
            $fatal(1, "transform polynomial index out of range");
        if (mac_start && mac_ready && (mac_row >= 6 || mac_col >= 5))
            $fatal(1, "MAC index out of range");
        if (st_start && st_ready && st_row >= 6)
            $fatal(1, "store index out of range");
        if (x_busy && !x_inverse && m_busy && x_bank == m_y_bank)
            $fatal(1, "forward/MAC y bank collision");
        if (x_busy && x_inverse && m_busy && x_bank == m_acc_bank)
            $fatal(1, "inverse/MAC accumulator bank collision");
        if (x_busy && x_inverse && s_busy && x_bank == s_bank)
            $fatal(1, "inverse/store accumulator bank collision");
        if (m_busy && s_busy && m_acc_bank == s_bank)
            $fatal(1, "MAC/store accumulator bank collision");
    end
`endif
endmodule
`default_nettype wire

`default_nettype none
// One product per clock. R=2^23 equals 8191 mod q. All inputs are unsigned
// canonical residues. The size bounds also hold for every 46-bit product:
// fold1 < 2^36, fold2 < 2^27, fold3 <= 2^23-1+15*8191 < 2*q.
// A final conditional subtraction therefore returns the unique canonical value.
module mldsa_mul_reduce(
    input wire clk,
    input wire [22:0] a, b,
    output reg [22:0] result
);
    localparam [23:0] Q = 24'd8380417;
    reg [22:0] a_q, b_q;
    // Both unsigned operands of each product fit the DSP48E1 25x18 signed
    // multiplier after zero extension. A separate register merges the limbs.
    (* use_dsp = "yes" *) reg [39:0] low_product;
    (* use_dsp = "yes" *) reg [28:0] high_product;
    reg [45:0] product;
    reg [35:0] fold1;
    reg [26:0] fold2;
    reg [23:0] fold3;
    always @(posedge clk) begin
        a_q <= a;
        b_q <= b;
        low_product <= a_q * b_q[16:0];
        high_product <= a_q * b_q[22:17];
        product <= {6'd0, low_product} + {high_product, 17'd0};
        fold1 <= {13'd0, product[22:0]} + {product[45:23], 13'd0} - {13'd0, product[45:23]};
        fold2 <= {4'd0, fold1[22:0]} + {1'b0, fold1[35:23], 13'd0} - {14'd0, fold1[35:23]};
        fold3 <= {1'b0, fold2[22:0]} + {7'd0, fold2[26:23], 13'd0} - {20'd0, fold2[26:23]};
        result <= fold3 >= Q ? fold3 - Q : fold3;
    end
endmodule

module polynomial_ram(
    input wire clk,
    input wire en_a, we_a,
    input wire [7:0] addr_a,
    input wire [22:0] d_a,
    output reg [22:0] q_a,
    input wire en_b, we_b,
    input wire [7:0] addr_b,
    input wire [22:0] d_b,
    output reg [22:0] q_b
);
    (* ram_style = "block" *) reg [22:0] mem [0:255];

    // Each port holds its read result during writes, and updates it only
    // on an enabled read. Active simultaneous writes have distinct addresses.
    always @(posedge clk)
        if (en_a) begin
            if (we_a) mem[addr_a] <= d_a;
            else q_a <= mem[addr_a];
        end
    always @(posedge clk)
        if (en_b) begin
            if (we_b) mem[addr_b] <= d_b;
            else q_b <= mem[addr_b];
        end
endmodule
`default_nettype wire
