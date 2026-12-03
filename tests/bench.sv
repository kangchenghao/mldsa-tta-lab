`timescale 1ns/1ps
module bench #(parameter PROGRAMMABLE=0);
`include "programs.svh"
    reg clk=0, reset=1, start=0, batch4=0;
    reg cfg_we=0;
    reg [7:0] cfg_addr=0;
    reg [76:0] cfg_word=0, image[0:255];
    always #5 clk=~clk;
    wire [1:0] out_job;
    wire [2:0] out_row;
    wire out_valid, complete;
    wire [7:0] out_index;
    wire [31:0] out_data;
    reg load_valid=0, out_read_en=0;
    reg [1:0] load_kind=0;
    reg [12:0] load_addr=0, out_read_addr=0;
    reg [22:0] load_data=0;
    wire load_ready;
    wire [22:0] out_read_data;
    mldsa_accel #(.PROGRAMMABLE(PROGRAMMABLE)) dut(
        .clk(clk), .reset(reset), .start(start), .batch4(batch4),
        .cfg_we(cfg_we), .cfg_addr(cfg_addr), .cfg_word(cfg_word),
        .load_valid(load_valid), .load_kind(load_kind), .load_addr(load_addr),
        .load_data(load_data), .load_ready(load_ready), .out_read_en(out_read_en),
        .out_read_addr(out_read_addr), .out_read_data(out_read_data),
        .out_valid(out_valid), .out_job(out_job), .out_row(out_row),
        .out_index(out_index), .out_data(out_data), .complete(complete));
    wire [2:0] ready=dut.ready, issue=dut.issue;
    wire x_inv=dut.x_inv, ctrl_done=dut.ctrl_done, x_done=dut.x_done;
    wire m_done=dut.m_done, s_done=dut.s_done;
    wire [1:0] x_job=dut.x_job, m_job=dut.m_job, s_job=dut.s_job;
    wire [2:0] x_poly=dut.x_poly, m_row=dut.m_row, m_col=dut.m_col, s_row=dut.s_row;

    reg [31:0] expected[0:6143];
    reg [22:0] matrix[0:7679], y[0:5119], twiddles[0:255];
    reg [6143:0] seen;
    reg [1023:0] gold_file, program_file, matrix_file, y_file, twiddle_file;
    reg measuring, loaded_any=0, trial_mode=0;
    integer base, size, config_index, k, section, words_to_load, overlap, override_words;
    integer entry_last, boundary, gaps, extra_loads, dest_index, restart_extra=0, before_trial;
    integer wall_edge=0, first_load_edge=-1, end_to_end=-1, cfg_seen=0, simultaneous_loads=0;
    integer jobs, needed, tick, writes, first_write, last_write, addr, i;
    integer issued_x, issued_m, issued_s, finished_x, finished_m, finished_s;
    reg saved_inv;
    reg [1:0] saved_x_job, saved_m_job, saved_s_job;
    reg [2:0] saved_x_poly, saved_m_row, saved_m_col, saved_s_row;
    task set_config(input integer logical_index);
        begin
            dest_index = entry_last ? ((logical_index+1)%size) : logical_index;
            cfg_we=1;
            cfg_addr=base+dest_index;
            cfg_word=image[base+dest_index];
            if ((^cfg_word)===1'bx) $fatal(1,"program word undefined");
        end
    endtask
    always @(posedge clk) begin
        wall_edge <= wall_edge+1;
        if (load_valid && load_ready && !loaded_any) begin
            first_load_edge <= wall_edge;
            loaded_any <= 1;
        end
        if (!reset && cfg_we) begin
            cfg_seen <= cfg_seen+1;
            if (load_valid && load_ready) simultaneous_loads <= simultaneous_loads+1;
        end
    end
    initial begin
        if (!$value$plusargs("JOBS=%d",jobs) || (jobs!=1 && jobs!=4) ||
            !$value$plusargs("EXPECTED=%s",gold_file) || !$value$plusargs("MATRIX=%s",matrix_file) ||
            !$value$plusargs("YVEC=%s",y_file) || !$value$plusargs("ZETAS=%s",twiddle_file))
            $fatal(1,"bench configuration");
        batch4=(jobs==4);
        needed=1536*jobs;
        overlap=$test$plusargs("OVERLAP");
        entry_last=$test$plusargs("ENTRY_LAST");
        boundary=$test$plusargs("BOUNDARY");
        gaps=0;
        extra_loads=0;
        size=0;
        config_index=0;
        if (PROGRAMMABLE) begin
            if (!$value$plusargs("PROG=%s",program_file)) $fatal(1,"program image missing");
            $readmemh(program_file,image);
            base=batch4 ? `TTA_BASE_4 : 0;
            size=batch4 ? `TTA_COUNT_4 : `TTA_COUNT_1;
            if ($value$plusargs("PROGRAM_WORDS=%d",override_words)) size=override_words;
            if (size<=0 || size>256-base) $fatal(1,"invalid program size");
        end
        $readmemh(gold_file,expected);
        $readmemh(matrix_file,matrix);
        $readmemh(y_file,y);
        $readmemh(twiddle_file,twiddles);
        repeat(2) @(negedge clk);
        reset=0;
        for (section=0;section<3;section=section+1) begin
            case (section)
                0: words_to_load=7680;
                1: words_to_load=1280*jobs;
                2: words_to_load=256;
            endcase
            for (k=0;k<words_to_load;k=k+1) begin
                if (overlap && config_index<size) begin
                    set_config(config_index);
                    config_index=config_index+1;
                end else cfg_we=0;
                load_valid=1;
                load_kind=section;
                load_addr=k;
                case (section)
                    0: load_data=matrix[k];
                    1: load_data=(boundary && k==0) ? (y[k]^1'b1) : y[k];
                    2: load_data=twiddles[k];
                endcase
                @(posedge clk);
                if (load_ready!==1'b1) $fatal(1,"load not accepted region=%0d addr=%0d",section,k);
                @(negedge clk);
                if (boundary && (k==7 || k==133)) begin
                    cfg_we=0;
                    load_valid=0;
                    gaps=gaps+2;
                    repeat(2) @(negedge clk);
                end
            end
        end
        load_valid=0;
        cfg_we=0;
        if (PROGRAMMABLE && !overlap) begin
            for (config_index=0;config_index<size;config_index=config_index+1) begin
                set_config(config_index);
                @(negedge clk);
            end
            cfg_we=0;
        end
        if (boundary) begin
            // Fix the very first operand on the final accepted load. The
            // datapath must commit it on the launch edge before the first read.
            load_valid=1; load_kind=1; load_addr=0; load_data=y[0];
            @(posedge clk);
            if (load_ready!==1'b1) $fatal(1,"final correction not accepted");
            @(negedge clk);
            load_valid=0;
            extra_loads=1;
        end
        if (size!=cfg_seen) $fatal(1,"program write count");
        $display("LOAD matrix=7680 y=%0d twiddles=256 program=%0d",1280*jobs,cfg_seen);
        if ($test$plusargs("ABORT_RESTART")) begin
            // The first transform stage writes scratch only. Abort early enough
            // that the operand image is intact, then restart without reloading.
            trial_mode=1;
            before_trial=wall_edge;
            start=1;
            @(negedge clk); start=0;
            repeat(12) @(negedge clk);
            if ((|dut.dp.x_valid)!==1'b1 || ready[0]!==1'b0) $fatal(1,"failed to arm abort");
            reset=1;
            repeat(2) @(negedge clk);
            reset=0;
            repeat(12) begin
                @(posedge clk); #1;
                if (dut.issue!==0 || out_valid!==0 || dut.dp.x_write!==0 ||
                    dut.dp.m_write!==0 || {x_done,m_done,s_done}!==0 || ready!==3'b111)
                    $fatal(1,"late operation after controller abort");
                @(negedge clk);
            end
            restart_extra=wall_edge-before_trial;
            trial_mode=0;
        end
        start=1;
        @(negedge clk);
        start=0;
    end

    always @(posedge clk) begin
        if (reset) begin
            measuring=0;
            tick=0;
            seen=0;
            writes=0;
            first_write=-1;
            last_write=-1;
            issued_x=0; issued_m=0; issued_s=0;
            finished_x=0; finished_m=0; finished_s=0;
        end else if (!trial_mode && (start || measuring)) begin
            measuring=1;
            if (tick > 180000) $fatal(1,"timeout, writes=%0d",writes);
            if ((^ready)===1'bx || (^issue)===1'bx || (issue & ~ready)!=0)
                $fatal(1,"unknown handshake or busy engine tick=%0d",tick);
            if (issue[0]) begin
                issued_x=issued_x+1;
                saved_inv=x_inv; saved_x_job=x_job; saved_x_poly=x_poly;
                if (x_inv) $display("I %0d inv %0d %0d -1",tick,x_job,x_poly);
                else $display("I %0d fwd %0d -1 %0d",tick,x_job,x_poly);
            end
            if (issue[1]) begin
                issued_m=issued_m+1;
                saved_m_job=m_job; saved_m_row=m_row; saved_m_col=m_col;
                $display("I %0d mac %0d %0d %0d",tick,m_job,m_row,m_col);
            end
            if (issue[2]) begin
                issued_s=issued_s+1;
                saved_s_job=s_job; saved_s_row=s_row;
                $display("I %0d store %0d %0d -1",tick,s_job,s_row);
            end
            // Capture the output register driven on this very edge after NBA.
            #1;
            if (x_done===1'b1) begin
                finished_x=finished_x+1;
                if (saved_inv) $display("C %0d inv %0d %0d -1",tick,saved_x_job,saved_x_poly);
                else $display("C %0d fwd %0d -1 %0d",tick,saved_x_job,saved_x_poly);
            end
            if (m_done===1'b1) begin
                finished_m=finished_m+1;
                $display("C %0d mac %0d %0d %0d",tick,saved_m_job,saved_m_row,saved_m_col);
            end
            if (s_done===1'b1) begin
                finished_s=finished_s+1;
                $display("C %0d store %0d %0d -1",tick,saved_s_job,saved_s_row);
            end
            if (out_valid===1'b1) begin
                if ((^{out_job,out_row,out_index,out_data})===1'bx)
                    $fatal(1,"unknown output tick=%0d",tick);
                addr=out_job*1536 + out_row*256 + out_index;
                if (out_job>=jobs || out_row>=6 || seen[addr] || out_data!==expected[addr] ||
                    dut.dp.output_words[addr]!==out_data[22:0])
                    $fatal(1,"output mismatch / duplicate tick=%0d addr=%0d got=%h expected=%h",
                           tick,addr,out_data,expected[addr]);
                seen[addr]=1'b1;
                writes=writes+1;
                if (first_write==-1) first_write=tick;
                if (writes==needed) begin
                    last_write=tick;
                    // wall_edge has advanced after NBA, yielding an inclusive count.
                    if (!loaded_any) $fatal(1,"no confirmed first accepted load");
                    end_to_end=wall_edge-first_load_edge;
                end
                $display("W %0d %0d %08x",tick,addr,out_data);
            end else if (out_valid!==1'b0) $fatal(1,"unknown output valid");
            if (last_write>=0 && tick==last_write+2) begin
                if (complete!==1'b1 || ctrl_done!==1'b1 || ready!==3'b111 || issued_x!=11*jobs ||
                    issued_m!=30*jobs || issued_s!=6*jobs || finished_x!=issued_x ||
                    finished_m!=issued_m || finished_s!=issued_s) $fatal(1,"command totals or drain");
                // The engine is idle; read back each word through its external,
                // synchronous result RAM port after timing the final actual write.
                for (i=0;i<needed;i=i+1) begin
                    @(negedge clk);
                    out_read_en=1;
                    out_read_addr=i;
                    @(posedge clk);
                    #1;
                    if (!seen[i] || out_read_data!==expected[i][22:0] || out_valid!==1'b0)
                        $fatal(1,"final RAM addr=%0d got=%h expected=%h",i,out_read_data,expected[i]);
                end
                $display("PASS first=%0d last=%0d words=%0d x=%0d m=%0d s=%0d",
                         first_write,last_write,writes,issued_x,issued_m,issued_s);
                $display("END_TO_END inclusive=%0d overlap_loads=%0d",end_to_end,simultaneous_loads);
                $display("LOAD_TEST gaps=%0d extra=%0d entry_last=%0d restart_edges=%0d",
                         gaps,extra_loads,entry_last,restart_extra);
                $finish;
            end
            tick=tick+1;
        end
    end
endmodule
