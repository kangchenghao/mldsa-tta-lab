// A flagged row holds the unnormalized inverse. After the last butterfly write
// another engine can start a STORE on this same edge.
wire s_write_valid;
wire [7:0] s_write_index;
wire [22:0] s_write_word;
generate if (DEFER_INV_SCALE) begin: deferred_store
    reg [23:0] unscaled;
    wire [4:0] new_mac_bank = mac_job * 6 + mac_row;
    wire inverse_finishes = x_write && x_final[WRITE_TAP] && x_inverse && x_round == 7;
    always @(posedge clk) begin
        if (rst) unscaled <= 0;
        else begin
            if (inverse_finishes) unscaled[x_bank] <= 1;
            // A first-column MAC may claim this same row on its predecessor's
            // final write edge. Its refill supersedes that inverse result.
            if (mac_start && mac_ready && mac_col == 0) unscaled[new_mac_bank] <= 0;
        end
    end

    `include "inv256.svh"
    wire [4:0] new_store_bank = st_job * 6 + st_row;
    reg scaling;
    always @(posedge clk) begin
        if (rst) scaling <= 0;
        else if (st_start && st_ready)
            // Select the row representation once. Forward the tag written by
            // an inverse on this edge, before its register update is visible.
            scaling <= unscaled[new_store_bank] || (inverse_finishes && x_bank == new_store_bank);
    end
    reg valid_q;
    reg [22:0] word_q;
    reg [7:0] index_q;
    always @(posedge clk) begin
        valid_q <= !rst && s_valid_q && scaling;
        if (s_valid_q && scaling) begin
            word_q <= normalize_256(acc_q0[s_bank]);
            index_q <= s_index_q;
        end
    end
    assign s_write_valid = valid_q || (s_valid_q && !scaling);
    assign s_write_index = valid_q ? index_q : s_index_q;
    assign s_write_word = valid_q ? word_q : acc_q0[s_bank];

`ifndef SYNTHESIS
    wire [4:0] new_inverse_bank = xf_job * 6 + xf_poly;
    always @(posedge clk) if (!rst) begin
        if (xf_start && xf_ready && xf_inverse && unscaled[new_inverse_bank])
            $fatal(1,"read of unnormalized accumulator by inverse");
        if (mac_start && mac_ready && mac_col != 0 &&
            (unscaled[new_mac_bank] || (inverse_finishes && x_bank == new_mac_bank)))
            $fatal(1,"read of unnormalized accumulator by MAC");
    end
`endif
end else begin: ordinary_store
    assign s_write_valid = s_valid_q;
    assign s_write_index = s_index_q;
    assign s_write_word = acc_q0[s_bank];
end endgenerate
