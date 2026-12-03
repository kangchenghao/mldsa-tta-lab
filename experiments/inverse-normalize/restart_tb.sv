`timescale 1ns/1ps
`default_nettype none
module restart_tb #(parameter DEFERRED=0);
    reg clk=0, rst=1, load_valid=0, xf_start=0, mac_start=0, st_start=0;
    reg [1:0] load_kind;
    reg [12:0] load_addr;
    reg [22:0] load_data;
    wire load_ready, xf_ready, xf_done, mac_ready, mac_done, st_ready, st_done, out_valid;
    reg [2:0] mac_col=0;
    reg xf_inverse=1;
    reg [1:0] xf_job=0, mac_job=0, store_job=0;
    reg [2:0] xf_poly=0, mac_row=0, store_row=0;
    wire [1:0] out_job;
    wire [2:0] out_row;
    wire [7:0] out_index;
    wire [31:0] out_data;
    reg [22:0] spectrum [0:255], gold [0:255], twiddles [0:255];
    integer i, writes, lead;
    always #5 clk=~clk;
    mldsa_datapath dut (
        .clk(clk),.rst(rst),.load_valid(load_valid),.load_kind(load_kind),.load_addr(load_addr),
        .load_data(load_data),.load_ready(load_ready),.xf_start(xf_start),.xf_inverse(xf_inverse),
        .xf_job(xf_job),.xf_poly(xf_poly),.xf_ready(xf_ready),.xf_done(xf_done),.mac_start(mac_start),
        .mac_job(mac_job),.mac_row(mac_row),.mac_col(mac_col),.mac_ready(mac_ready),.mac_done(mac_done),
        .st_start(st_start),.st_job(store_job),.st_row(store_row),.st_ready(st_ready),.st_done(st_done),
        .out_valid(out_valid),.out_job(out_job),.out_row(out_row),.out_index(out_index),.out_data(out_data),
        .out_read_en(1'b0),.out_read_addr(13'd0)
    );

    wire final_inverse_write = dut.x_write && dut.x_final[dut.WRITE_TAP] &&
                               dut.x_round==7 && (DEFERRED || dut.x_scale);

    task load(input [1:0] kind, input [12:0] address, input [22:0] word_value);
        begin
            load_valid=1; load_kind=kind; load_addr=address; load_data=word_value;
            if (load_ready !== 1'b1) $fatal(1,"unexpected load stall");
            @(negedge clk);
        end
    endtask

    task check_store(input integer normalized, service);
        integer edges, base;
        reg [22:0] expected;
        begin
            if (st_ready !== 1'b1) $fatal(1,"store was not accepted at requested edge");
            base=(store_job*6+store_row)*256;
            st_start=1; @(negedge clk); st_start=0;
            if (out_valid!==1'b0 || st_done!==1'b0) $fatal(1,"stale output on accepted store edge");
            writes=0; edges=1;
            while (st_done !== 1'b1) begin
                @(negedge clk); edges=edges+1;
                if (out_valid) begin
                    expected=normalized ? gold[writes] : spectrum[writes];
                    if (edges!=service-255+writes || out_job!==store_job || out_row!==store_row ||
                        out_index!==writes[7:0] || out_data!=={9'd0,expected} ||
                        dut.output_words[base+writes]!==expected)
                        $fatal(1,"checked store mismatch at %0d on edge %0d",writes,edges);
                    writes=writes+1;
                end
            end
            if (edges!=service || writes!=256) $fatal(1,"store cadence or length incorrect");
        end
    endtask

    // A first-column MAC loads a known spectrum through real RAM write ports.
    // It overwrites the partially transformed row after a reset.
    task fill_row;
        begin
            if (mac_ready !== 1'b1) $fatal(1,"MAC busy on restart");
            mac_start=1; @(negedge clk); mac_start=0;
            while (mac_done !== 1'b1) @(negedge clk);
            if (mac_job==0 && mac_row==0)
                for (i=0; i<256; i=i+1)
                    if (dut.acc_banks[0].words.mem[i] !== spectrum[i]) $fatal(1,"MAC refill mismatch");
        end
    endtask

    task start_inverse;
        begin
            if (xf_ready !== 1'b1) $fatal(1,"inverse busy on restart");
            xf_start=1; @(negedge clk); xf_start=0;
        end
    endtask

    task abort_engine;
        begin
            rst=1; @(negedge clk);
            if (xf_done || st_done || mac_done || out_valid) $fatal(1,"stale output on reset");
            rst=0;
            // Expose any late tag or scale write left in the pipeline.
            repeat(12) begin
                @(negedge clk);
                if (!xf_ready || !mac_ready || !st_ready || xf_done || st_done || mac_done || out_valid)
                    $fatal(1,"unexpected operation after reset");
            end
        end
    endtask

    initial begin
        $readmemh("spectrum.hex",spectrum);
        $readmemh("inverse-gold.hex",gold);
        $readmemh("vectors/zetas.hex",twiddles);
        repeat(3) @(negedge clk); rst=0; @(negedge clk);
        for (i=0; i<256; i=i+1) load(0,i,spectrum[i]);
        for (i=0; i<256; i=i+1) load(1,i,23'd1);
        for (i=0; i<256; i=i+1) load(2,i,twiddles[i]);
        if ($test$plusargs("CROSS_JOB_STORES")) begin
            for (i=0; i<256; i=i+1) load(0,25*256+i,spectrum[i]); // A[row 5, col 0]
            for (i=0; i<256; i=i+1) load(1,5*256+i,23'd1);       // y[job 1, col 0]
            load_valid=0; @(negedge clk);
            mac_job=0; mac_row=5; fill_row();
            mac_job=1; mac_row=0; fill_row();
            xf_job=1; xf_poly=0; start_inverse();
            while (!final_inverse_write) @(negedge clk);
            // An inverse finishes in bank 6 while STORE accepts plain bank 5.
            store_job=0; store_row=5; check_store(0,258);
            store_job=1; store_row=0; check_store(1,258+DEFERRED);
            store_job=0; store_row=5; check_store(0,258);
            // Refill and launch a same-edge *matching* nonzero-bank store.
            fill_row();
            start_inverse();
            while (!final_inverse_write) @(negedge clk);
            store_job=1; store_row=0; check_store(1,258+DEFERRED);
            store_job=0; store_row=5; check_store(0,258);
            $display("CROSS_JOB_PASS banks=5,6 stores=5 words=1280");
            $finish;
        end
        load_valid=0; @(negedge clk);
        fill_row();
        start_inverse();
        while (!(dut.x_issue && dut.x_round==7 && dut.x_step==119)) @(negedge clk);
        abort_engine();
        fill_row();
        check_store(0,258);
        start_inverse();
        if ($test$plusargs("SAME_EDGE_STORE")) begin
            while (!final_inverse_write) @(negedge clk);
            if (xf_ready || !st_ready) $fatal(1,"incorrect same-edge engine readiness");
            check_store(1,258+DEFERRED);
            $display("SAME_EDGE_STORE_PASS");
            $finish;
        end
        if ($test$plusargs("EARLY_TRANSFORM")) begin
            while (!final_inverse_write) @(negedge clk);
            if (xf_ready!==1'b0) $fatal(1,"transform can reissue on own final write");
            xf_start=1; @(negedge clk); xf_start=0;
            if (!xf_done || !xf_ready || dut.x_busy) $fatal(1,"early transform pulse did not drain cleanly");
            xf_inverse=0;
            start_inverse();
            while (xf_done !== 1'b1) @(negedge clk);
            check_store(1,258+DEFERRED);
            $display("INDEPENDENT_FORWARD_PASS");
            $finish;
        end
        while (xf_done !== 1'b1) @(negedge clk);
        if ($value$plusargs("REFILL_LEAD=%d",lead)) begin
            if (lead<0 || lead>2) $fatal(1,"unsupported refill lead");
            fork
                check_store(1,258+DEFERRED);
                begin
                    while (!(out_valid && out_index==254-lead)) @(negedge clk);
                    $display("REFILL_ISSUE lead=%0d previous_write=%0d",lead,out_index);
                    fill_row();
                end
            join
            check_store(0,258);
            $display("REFILL_BOUNDARY_PASS lead=%0d",lead);
            $finish;
        end
        if ($test$plusargs("ILLEGAL_MAC")) begin
            mac_col=1; mac_start=1; @(negedge clk);
            $fatal(1,"illegal accumulator MAC read escaped");
        end
        if ($test$plusargs("ILLEGAL_INVERSE")) begin
            start_inverse();
            $fatal(1,"illegal accumulator inverse read escaped");
        end
        check_store(1,258+DEFERRED);
        check_store(1,258+DEFERRED);
        st_start=1; @(negedge clk); st_start=0;
        while (!(out_valid && out_index==127)) @(negedge clk);
        abort_engine();
        fill_row();
        start_inverse();
        while (xf_done !== 1'b1) @(negedge clk);
        check_store(1,258+DEFERRED);
        fill_row();
        check_store(0,258);
        start_inverse();
        while (!final_inverse_write) @(negedge clk);
        // The final inverse and the next col0 MAC touch their bank on
        // different physical edges, despite both operations changing its tag.
        fill_row();
        check_store(0,258);
        $display("RESTART_PASS inverse_abort=1 store_abort=1 stores=6");
        $finish;
    end
    initial begin repeat(10000) @(negedge clk); $fatal(1,"restart timeout"); end
endmodule
`default_nettype wire
