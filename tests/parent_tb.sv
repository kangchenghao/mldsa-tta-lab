`timescale 1ns/1ps
`default_nettype none
module parent_tb #(parameter PROGRAMMABLE=1);
`include "programs.svh"
    reg clk=0, reset=1, start=0, batch4=0, cfg_we=0, load_valid=0, out_read_en=0;
    reg [7:0] cfg_addr;
    reg [76:0] cfg_word, program_image [0:255];
    reg [1:0] load_kind;
    reg [12:0] load_addr, out_read_addr;
    reg [22:0] load_data;
    wire load_ready, complete, out_valid, out_read_valid;
    wire [1:0] out_job;
    wire [2:0] out_row;
    wire [7:0] out_index;
    wire [31:0] out_data;
    wire [22:0] out_read_data;
    always #5 clk=~clk;
    mldsa_parent #(.PROGRAMMABLE(PROGRAMMABLE)) dut (.*);

    reg [22:0] matrix [0:7679], y [0:5119], twiddles [0:255], gold [0:6143];
    reg [6143:0] seen=0;
    integer jobs, seed, needed, size, base, region, length, i;
    integer edge_no=0, first_load=-1, host_start=-1, core_start=-1;
    integer last_write=-1, last_visible=-1, last_readback=-1;
    integer writes=0, visible=0, reads=0, accepted_loads=0, accepted_cfg=0;
    integer address, core_compute, parent_compute, to_write, to_visible, to_readback;
    integer previous_core_address, previous_read_address, delayed_read_address;
    reg [31:0] previous_core_word;
    reg previous_core_valid, previous_read=0, delayed_read=0;
    reg finished=0;
    reg workbench;
    integer first_row, override_words, measured_tick;
    reg [8*256-1:0] program_name;

    // Optional host layout for the workbench. Swapping rows is its own inverse.
    function integer host_word(input integer index, words_per_row);
        integer row;
        begin
            row=(index / words_per_row) % 6;
            if (row==0) host_word=index+first_row*words_per_row;
            else if (row==first_row) host_word=index-first_row*words_per_row;
            else host_word=index;
        end
    endfunction

    task send_load(input integer section, index, input [22:0] word_value);
        begin
            load_valid=1; load_kind=section; load_addr=index; load_data=word_value;
            if (load_ready!==1'b1) $fatal(1,"host stalled during the loading phase");
            @(negedge clk);
        end
    endtask

    initial begin
        if (!$value$plusargs("JOBS=%d",jobs) || (jobs!=1 && jobs!=4)) $fatal(1,"expected +JOBS=1 or 4");
        if (!$value$plusargs("SEED=%d",seed) || (seed!=0 && seed!=1)) $fatal(1,"expected +SEED=0 or 1");
        batch4=(jobs==4);
        needed=jobs*1536;
        size=PROGRAMMABLE ? (batch4 ? `TTA_COUNT_4 : `TTA_COUNT_1) : 0;
        base=batch4 ? `TTA_BASE_4 : 0;
        workbench=$test$plusargs("WORKBENCH");
        first_row=0;
        if ($value$plusargs("HOST_FIRST_ROW=%d",first_row) &&
            (!workbench || first_row<0 || first_row>5)) $fatal(1,"invalid host row map");
        if ($value$plusargs("WORDS=%d",override_words)) begin
            if (!workbench || !PROGRAMMABLE || override_words<1 ||
                override_words>(batch4 ? 192 : 64)) $fatal(1,"invalid program length");
            size=override_words;
        end
        $readmemh($sformatf("vectors/matrix-%0d.hex",seed),matrix);
        $readmemh($sformatf("vectors/expected-%0d.hex",seed),gold);
        $readmemh("vectors/y.hex",y);
        $readmemh("vectors/zetas.hex",twiddles);
        if ($value$plusargs("PROGRAM=%s",program_name)) $readmemh(program_name,program_image);
        else $readmemh("vectors/programs.hex",program_image);
        repeat(3) @(negedge clk);
        reset=0;
        @(negedge clk);
        // Abort a read between host acceptance and response; input requests
        // asserted on the synchronous reset edge must never reach the core.
        out_read_en=1; out_read_addr=0;
        @(negedge clk);
        reset=1; cfg_we=1; load_valid=1; start=1;
        @(negedge clk);
        reset=0; cfg_we=0; load_valid=0; start=0; out_read_en=0;
        repeat(3) @(negedge clk);
        for (region=0;region<3;region=region+1) begin
            case (region)
                0: length=7680;
                1: length=1280*jobs;
                2: length=256;
            endcase
            for (i=0;i<length;i=i+1)
                case (region)
                    0: send_load(region,i,matrix[host_word(i,1280)]);
                    1: send_load(region,i,y[i]);
                    2: send_load(region,i,twiddles[i]);
                endcase
        end
        load_valid=0;
        for (i=0;i<size;i=i+1) begin
            cfg_we=1; cfg_addr=base+i; cfg_word=program_image[base+i];
            @(negedge clk);
        end
        cfg_we=0;
        start=1;
        @(negedge clk);
        start=0;
        if (load_ready!==1'b0) $fatal(1,"busy phase must close the host load port");
        // Stale host inputs during computation must not become core commands.
        start=1; cfg_we=1; cfg_addr=base+1; cfg_word=0;
        load_valid=1; load_kind=0; load_addr=7; load_data=0;
        @(negedge clk);
        start=0; cfg_we=0; load_valid=0;
        while (visible < needed) @(negedge clk);
        for (i=0;i<needed;i=i+1) begin
            out_read_en=1; out_read_addr=host_word(i,256);
            @(negedge clk);
        end
        out_read_en=0;
        repeat(3) @(negedge clk);
        if (reads!=needed || writes!=needed || visible!=needed || complete!==1 || load_ready!==1)
            $fatal(1,"incorrect readback count, completion or idle state");
        if (accepted_loads!=7680+1280*jobs+256 || accepted_cfg!=size)
            $fatal(1,"core accepted incorrect request count");
        core_compute=last_write-core_start+1;
        parent_compute=last_visible-host_start+1;
        to_write=last_write-first_load+1;
        to_visible=last_visible-first_load+1;
        to_readback=last_readback-first_load+1;
        if (core_start!=host_start+1 || last_visible!=last_write+1 ||
            (!workbench && core_compute!=(batch4 ? 54885 : 14178)) ||
            to_visible!=accepted_loads+accepted_cfg+parent_compute ||
            to_readback!=to_visible+needed+2)
            $fatal(1,"parent or core boundary cycle changed");
        // After sticky completion, start a new transaction without a reset.
        // The old complete level must not reopen the load port during launch.
        finished=1;
        start=1;
        @(negedge clk); start=0;
        repeat(4) begin
            if (complete!==0 || load_ready!==0) $fatal(1,"stale completion after restart");
            @(negedge clk);
        end
        reset=1;
        repeat(3) @(negedge clk);
        reset=0;
        repeat(3) @(negedge clk);
        if (complete!==0 || out_valid!==0 || out_read_valid!==0 || load_ready!==1)
            $fatal(1,"failed to reenter idle after abort");
        $display("PARENT_PASS words=%0d core_compute=%0d parent_compute=%0d serial_to_write=%0d serial_to_visible=%0d serial_to_readback=%0d",
            writes,core_compute,parent_compute,to_write,to_visible,to_readback);
        $finish;
    end

    always @(posedge clk) begin
        edge_no=edge_no+1;
        if (edge_no>(workbench ? 300000 : 100000)) $fatal(1,"parent benchmark timeout");
        if (!finished) begin
            if (!reset && load_ready && load_valid && first_load<0) first_load=edge_no;
            if (!reset && load_ready && start && !load_valid && !cfg_we) begin
                if (host_start>=0) $fatal(1,"duplicate host launch");
                host_start=edge_no;
            end
            if (dut.start_q===1'b1 && !dut.reset_q) begin
                if (core_start>=0) $fatal(1,"duplicate core launch");
                core_start=edge_no;
            end
            if (dut.load_valid_q===1'b1) begin
                if (dut.core_load_ready!==1'b1) $fatal(1,"unaccepted load in flight");
                accepted_loads=accepted_loads+1;
            end
            if (dut.core_cfg_we===1'b1) accepted_cfg=accepted_cfg+1;
            if (workbench && core_start>=0) begin
                measured_tick=edge_no-core_start;
                if (dut.core.issue[0] && dut.core.x_inv)
                    $display("I %0d inv %0d %0d -1",measured_tick,dut.core.x_job,dut.core.x_poly);
                if (dut.core.issue[0] && !dut.core.x_inv)
                    $display("I %0d fwd %0d -1 %0d",measured_tick,dut.core.x_job,dut.core.x_poly);
                if (dut.core.issue[1])
                    $display("I %0d mac %0d %0d %0d",measured_tick,dut.core.m_job,dut.core.m_row,dut.core.m_col);
                if (dut.core.issue[2])
                    $display("I %0d store %0d %0d -1",measured_tick,dut.core.s_job,dut.core.s_row);
            end
        end
        previous_core_valid=dut.core_valid && !reset && !dut.reset_q;
        previous_core_address=dut.core_job*1536+dut.core_row*256+dut.core_index;
        previous_core_word=dut.core_data;
        #1;
        if (workbench && !finished && core_start>=0) begin
            if (dut.core.x_done) $display("D %0d ntt",measured_tick);
            if (dut.core.m_done) $display("D %0d mac",measured_tick);
            if (dut.core.s_done) $display("D %0d store",measured_tick);
        end
        if (!finished && dut.core_valid===1'b1) begin
            address=dut.core_job*1536+dut.core_row*256+dut.core_index;
            if ((^address)===1'bx || address>=needed || seen[address] ||
                (^gold[host_word(address,256)])===1'bx || dut.core_data!=={9'd0,gold[host_word(address,256)]} ||
                dut.core.dp.output_words[address]!==gold[host_word(address,256)])
                $fatal(1,"physical RAM write mismatch at %0d",address);
            seen[address]=1;
            writes=writes+1;
            last_write=edge_no;
            $display("W %0d %0d %08x",edge_no-core_start,address,dut.core_data);
        end
        if (core_start>=0 && !finished && out_valid!==previous_core_valid)
            $fatal(1,"parent output validity differs from previous core write");
        if (out_valid===1'b1 && !finished) begin
            address=out_job*1536+out_row*256+out_index;
            if (address!==previous_core_address || out_data!==previous_core_word ||
                (^gold[host_word(address,256)])===1'bx || out_data!=={9'd0,gold[host_word(address,256)]})
                $fatal(1,"registered output mismatch at %0d",address);
            last_visible=edge_no;
            visible=visible+1;
            if (workbench && out_index==255)
                $display("ROW %0d %0d %0d",out_job,(host_word(address,256)/256)%6,edge_no-first_load+1);
        end
        if (reset) begin
            previous_read=0;
            delayed_read=0;
        end else begin
            if (out_read_valid!==delayed_read) $fatal(1,"readback valid latency");
            if (out_read_valid) begin
                if (delayed_read_address!=host_word(reads,256) || !seen[delayed_read_address] ||
                    out_read_data!==gold[reads]) $fatal(1,"readback mismatch at %0d",delayed_read_address);
                reads=reads+1;
                last_readback=edge_no;
            end
            delayed_read=previous_read;
            delayed_read_address=previous_read_address;
            previous_read=out_read_en;
            previous_read_address=out_read_addr;
        end
    end
endmodule
`default_nettype wire
