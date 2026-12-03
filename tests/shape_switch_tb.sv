`timescale 1ns/1ps
`default_nettype none
// CONTROLLER 0: runtime image; 1: matched two-mode table; 2: stock 6x5 table.
module shape_switch_tb #(parameter CONTROLLER=0);
    reg clk=0, reset=1, start=0, batch4=0, cfg_we=0, load_valid=0, out_read_en=0;
    reg [7:0] cfg_addr=0;
    reg [76:0] cfg_word=0;
    reg [1:0] load_kind=0;
    reg [12:0] load_addr=0, out_read_addr=0;
    reg [22:0] load_data=0;
    wire load_ready, complete, out_valid, out_read_valid;
    wire [1:0] out_job;
    wire [2:0] out_row;
    wire [7:0] out_index;
    wire [31:0] out_data;
    wire [22:0] out_read_data;
    always #5 clk=~clk;
    mldsa_parent #(.PROGRAMMABLE(CONTROLLER==0)) dut (.*);

    reg [22:0] matrix [0:7679], twiddles [0:255], vectors [0:5119], gold [0:6143];
    reg [76:0] programs [0:255];
    // Tiled runs use the same transactions and scoreboards with an explicit
    // per-tile operand stream: {load_kind[1:0], load_addr[12:0], data[22:0]}.
    reg [37:0] transfers [0:16383];
    integer seed, full_words, small_words, req, size, base, i, requested, generated;
    integer cycle=0, first_load, core_start, physical_last, requested_first, requested_last;
    integer responses_last, idle_after_compute;
    integer loads, configs, writes, responses, visible_wanted, addr;
    integer forwards, inverses, macs, stores;
    integer tiled, manifest, num_loads, selector, drain_edge, skip_discarded;
    reg checking=0, run_started=0;
    reg [1535:0] written, streamed;
    integer pending1, pending2;
    reg valid1=0, valid2=0;

    task load_word(input integer section, index, input [22:0] data);
        begin
            if (load_ready!==1'b1) $fatal(1,"host load rejected");
            load_valid=1; load_kind=section; load_addr=index; load_data=data;
            @(negedge clk);
        end
    endtask

    initial begin
        if (!$value$plusargs("SEED=%d", seed) ||
            !$value$plusargs("FULL_WORDS=%d", full_words) ||
            !$value$plusargs("SMALL_WORDS=%d", small_words)) $fatal(1,"missing arguments");
        tiled=$test$plusargs("TILES");
        skip_discarded=$test$plusargs("DISCARD_PADDING");
        if (tiled) begin
            manifest=$fopen("transactions.txt","r");
            if (!manifest) $fatal(1,"missing tile manifest");
        end else begin
            $readmemh($sformatf("matrix-%0d.hex",seed),matrix);
            $readmemh($sformatf("inputs-%0d.hex",seed),vectors);
            $readmemh("twiddles.hex",twiddles);
        end
        $readmemh($sformatf("gold-%0d.hex",seed),gold);
        $readmemh("shapes.hex",programs);
        repeat (3) @(negedge clk);
        reset=0;
        while (load_ready!==1'b1) @(negedge clk);
        // Run all four requests on one instance with no intervening reset.
        for (req=0;req<4;req=req+1) begin
            requested=(req%2==1) ? 1024 : 1536;
            generated=(CONTROLLER==2) ? 1536 : requested;
            written=0; streamed=0;
            first_load=-1; core_start=-1; requested_first=-1; requested_last=-1;
            physical_last=-1; responses_last=-1; idle_after_compute=-1;
            loads=0; configs=0; writes=0; responses=0; visible_wanted=0;
            forwards=0; inverses=0; macs=0; stores=0; run_started=0; checking=1;
            drain_edge=-1;
            if (tiled) begin
                if ($fscanf(manifest,"%d %d %d %d %d\n",requested,generated,selector,size,num_loads)!=5 ||
                    num_loads<=0 || num_loads>16384 || size>num_loads || requested>generated ||
                    generated>1536 || !(selector==0 || selector==1)) $fatal(1,"bad tile manifest");
                base=selector ? 64 : 0;
                if (CONTROLLER==0 && req>=2 && size>0 && $test$plusargs("REPLACE_ENTRY"))
                    $readmemh($sformatf("phase%0d.hex",req),programs,base,base+size-1);
                $readmemh($sformatf("loads-%0d.hex",req),transfers,0,num_loads-1);
                for (i=0;i<num_loads;i=i+1) begin
                    // Independent config and operand ports may accept together.
                    cfg_we=(i<size && CONTROLLER==0);
                    if (cfg_we) begin cfg_addr=base+i; cfg_word=programs[base+i]; end
                    load_word(transfers[i][37:36],transfers[i][35:23],transfers[i][22:0]);
                end
                batch4=selector;
            end else begin
              if (req==0) begin
                for (i=0;i<7680;i=i+1) load_word(0,i,matrix[i]);
                for (i=0;i<256;i=i+1) load_word(2,i,twiddles[i]);
              end
              // The frozen table consumes a fifth zero vector for a 4x4 request.
              for (i=0;i<((generated==1024)?1024:1280);i=i+1)
                load_word(1,i,vectors[req*1280+i]);
              load_valid=0;
              base=(req%2==1) ? 64 : 0;
              size=(req%2==1) ? small_words : full_words;
              if (CONTROLLER==0 && req<2)
                for (i=0;i<size;i=i+1) begin
                    cfg_we=1; cfg_addr=base+i; cfg_word=programs[base+i];
                    @(negedge clk);
                end
              // The two-shape pair uses the second entry for 4x4; the
              // stock controller always selects its single-job schedule.
              batch4=(req%2==1 && CONTROLLER!=2);
            end
            load_valid=0; cfg_we=0;
            start=1; @(negedge clk); start=0;
            while (visible_wanted!=requested) @(negedge clk);
            // Start as early as the contract allows under a single sequential
            // read scan after the last requested visible word. Padding may
            // leave the datapath busy computing two discarded output rows.
            for (i=0;i<requested;i=i+1) begin
                out_read_en=1; out_read_addr=i; @(negedge clk);
            end
            out_read_en=0;
            while (responses!=requested || idle_after_compute<0) @(negedge clk);
            if (writes!=generated || $countones(streamed)!=generated ||
                !complete || !load_ready || first_load<0 || core_start<0)
                $fatal(1,"request %0d did not drain (%0d/%0d writes)",req,writes,generated);
            $display("SHAPE %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                req,loads,configs,((generated==0)?drain_edge:physical_last)-core_start+1,
                (requested==0)?0:requested_first-core_start+1,
                (requested==0)?0:requested_last-core_start+1,
                (requested==0)?0:responses_last-first_load+1,
                (responses_last>idle_after_compute ? responses_last : idle_after_compute)-first_load+1,
                writes,responses,forwards,inverses,macs,stores);
            checking=0;
        end
        $display("SHAPES_PASS");
        $finish;
    end

    always @(posedge clk) begin
        cycle=cycle+1;
        if (cycle>150000) $fatal(1,"timeout during request %0d",req);
        if (checking && load_ready && load_valid && first_load<0) first_load=cycle;
        if (checking && dut.load_valid_q) begin
            if (!dut.core_load_ready) $fatal(1,"core dropped an operand");
            loads=loads+1;
        end
        if (checking && dut.core_cfg_we) configs=configs+1;
        if (checking && dut.start_q) begin
            if (run_started) $fatal(1,"duplicate launch");
            run_started=1;
            core_start=cycle;
        end
        if (checking && dut.core.issue[0]) begin
            if (dut.core.x_inv) inverses=inverses+1;
            else forwards=forwards+1;
        end
        if (checking && dut.core.issue[1]) macs=macs+1;
        if (checking && dut.core.issue[2]) stores=stores+1;
        #1;
        if (checking && dut.core_valid===1'b1) begin
            addr=dut.core_job*1536+dut.core_row*256+dut.core_index;
            if ((^addr)===1'bx || addr>=generated || written[addr] ||
                ((!skip_discarded || addr<requested) && ((^gold[req*1536+addr])===1'bx ||
                    dut.core_data!=={9'd0,gold[req*1536+addr]})) ||
                dut.core.dp.output_words[addr]!==dut.core_data[22:0])
                $fatal(1,"incorrect physical write request %0d address %0d expected=%06x got=%06x",
                       req,addr,gold[req*1536+addr],dut.core_data);
            written[addr]=1;
            writes=writes+1;
            physical_last=cycle;
            if (addr<requested) begin
                if (requested_first<0) requested_first=cycle;
                requested_last=cycle;
            end
        end
        if (checking && out_valid===1'b1) begin
            addr=out_job*1536+out_row*256+out_index;
            if ((^addr)===1'bx || addr>=generated || !written[addr] || streamed[addr] ||
                ((!skip_discarded || addr<requested) && out_data!=={9'd0,gold[req*1536+addr]}))
                $fatal(1,"incorrect host stream request %0d address %0d",req,addr);
            streamed[addr]=1;
            if (addr<requested) visible_wanted=visible_wanted+1;
        end
        if (checking && run_started && dut.core_complete && drain_edge<0)
            drain_edge=cycle;
        if (checking && run_started && complete && load_ready && idle_after_compute<0)
            idle_after_compute=cycle;
        if (!reset && checking && out_read_valid!==valid2)
            $fatal(1,"readback latency mismatch");
        if (checking && out_read_valid===1'b1) begin
            if (pending2!=responses || pending2>=requested || !written[pending2] ||
                out_read_data!==gold[req*1536+pending2])
                $fatal(1,"incorrect synchronous read request %0d address %0d",req,pending2);
            responses=responses+1;
            responses_last=cycle;
            if (tiled) $display("R %0d %0d %06x",req,pending2,out_read_data);
        end
        valid2=valid1; pending2=pending1;
        valid1=out_read_en; pending1=out_read_addr;
    end
endmodule
`default_nettype wire
