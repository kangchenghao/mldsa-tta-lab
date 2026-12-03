`timescale 1ns/1ps
`default_nettype none
module residency_tb #(parameter PROGRAMMABLE=1);
    localparam MATRIX_WORDS=7680, INPUT_WORDS=1280, OUTPUT_WORDS=1536;
    reg clk=0, reset=1, start=0, batch4=0, load_valid=0, cfg_we=0;
    reg [1:0] load_kind=0;
    reg [12:0] load_addr=0;
    reg [22:0] load_data=0;
    reg [7:0] cfg_addr=0;
    reg [76:0] cfg_word=0;
    wire load_ready, complete, out_valid, out_read_valid;
    wire [1:0] out_job;
    wire [2:0] out_row;
    wire [7:0] out_index;
    wire [31:0] out_data;
    wire [22:0] out_read_data;
    reg scan=0, read_from_stream=0;
    reg [12:0] scan_address=0;
    wire out_read_en = scan || (read_from_stream && out_valid);
    wire [12:0] out_read_addr = scan ? scan_address : {2'b0,out_row,out_index};
    always #5 clk=~clk;
    mldsa_parent #(.PROGRAMMABLE(PROGRAMMABLE)) dut (.*);

    reg [22:0] matrix [0:MATRIX_WORDS-1], inputs [0:4*INPUT_WORDS-1];
    reg [22:0] gold [0:4*OUTPUT_WORDS-1], twiddles [0:255];
    reg [76:0] program_image [0:255];
    reg [OUTPUT_WORDS-1:0] written, streamed, requested, returned;
    integer request_no, edge_no=0, overall_first=-1, previous_end=-1;
    integer first_load, core_start, last_write, last_stream, first_response, last_response;
    integer load_count[0:2], cfg_count, shared_edges, read_count, region, n, i, cfg_i;
    integer address, previous_address=0, delayed_address=0;
    reg sampled_read, previous_read=0, delayed_read=0, tracking=0;
    reg [12:0] sampled_address;
    string plan_path, program_path;
    integer plan_fd, matrix_seed, vector_no, load_matrix, load_input, load_constants;
    integer config_primary, config_secondary, parallel_config, live_read, secondary_entry, rewrite_primary;
    integer forwards, inverses, macs, stores;

    // A valid stream contains data one registered hop after the physical write.
    // Earliest-read mode uses only the public stream to choose its address.
    always @(posedge clk) begin
        edge_no=edge_no+1;
        if (edge_no>110000) $fatal(1,"request sequence timed out");
        sampled_read=out_read_en;
        sampled_address=out_read_addr;
        if (tracking) begin
            if (load_valid && load_ready && first_load<0) first_load=edge_no;
            if (dut.load_valid_q) begin
                if (dut.core_load_ready!==1) $fatal(1,"load dropped by core");
                load_count[dut.load_kind_q]=load_count[dut.load_kind_q]+1;
            end
            if (dut.core_cfg_we) cfg_count=cfg_count+1;
            if (rewrite_primary && dut.core_cfg_we && dut.core_cfg_addr>=64)
                $fatal(1,"single-entry update touched the other entry");
            if (dut.core_cfg_we && dut.load_valid_q) shared_edges=shared_edges+1;
            if (dut.core.issue[0]) begin
                if (dut.core.x_inv) inverses=inverses+1;
                else forwards=forwards+1;
            end
            if (dut.core.issue[1]) macs=macs+1;
            if (dut.core.issue[2]) stores=stores+1;
            if (dut.start_q) begin
                if (core_start>=0) $fatal(1,"multiple starts for one request");
                core_start=edge_no;
            end
            if (out_read_en) begin
                if ((^out_read_addr)===1'bx || out_read_addr>=OUTPUT_WORDS ||
                    !written[out_read_addr] || requested[out_read_addr])
                    $fatal(1,"duplicate read or read issued ahead of write");
                requested[out_read_addr]=1;
            end
        end
        #1;
        if (tracking && dut.core_valid) begin
            address=dut.core_row*256+dut.core_index;
            if ((^address)===1'bx || dut.core_job!==0 || address>=OUTPUT_WORDS ||
                written[address] || (^gold[vector_no*OUTPUT_WORDS+address])===1'bx ||
                dut.core_data!=={9'b0,gold[vector_no*OUTPUT_WORDS+address]} ||
                dut.core.dp.output_words[address]!==gold[vector_no*OUTPUT_WORDS+address])
                $fatal(1,"physical write mismatch, request %0d address %0d",request_no,address);
            written[address]=1;
            last_write=edge_no;
        end
        if (tracking && out_valid) begin
            address=out_row*256+out_index;
            if ((^address)===1'bx || out_job!==0 || address>=OUTPUT_WORDS ||
                !written[address] || streamed[address] ||
                out_data!=={9'b0,gold[vector_no*OUTPUT_WORDS+address]})
                $fatal(1,"stream mismatch, request %0d address %0d",request_no,address);
            streamed[address]=1;
            last_stream=edge_no;
        end
        if (tracking) begin
            if (out_read_valid!==delayed_read) $fatal(1,"bad read response latency");
            if (out_read_valid) begin
                if (!requested[delayed_address] || returned[delayed_address] ||
                    out_read_data!==gold[vector_no*OUTPUT_WORDS+delayed_address])
                    $fatal(1,"read response mismatch, request %0d address %0d",request_no,delayed_address);
                returned[delayed_address]=1;
                read_count=read_count+1;
                if (first_response<0) first_response=edge_no;
                last_response=edge_no;
            end
        end
        delayed_read=previous_read;
        delayed_address=previous_address;
        previous_read=sampled_read;
        previous_address=sampled_address;
    end

    task drive_config(input integer index);
        integer image_address;
        begin
            cfg_we=1;
            image_address=index<config_primary ? index : 64+index-config_primary;
            cfg_addr=rewrite_primary && index>=config_primary ? index-config_primary : image_address;
            cfg_word=program_image[image_address];
        end
    endtask

    initial begin
        if (!$value$plusargs("PLAN=%s",plan_path) || !$value$plusargs("IMAGE=%s",program_path))
            $fatal(1,"expected a request plan and program image");
        plan_fd=$fopen(plan_path,"r");
        if (plan_fd==0) $fatal(1,"cannot open request plan");
        $readmemh("vectors/y.hex",inputs);
        $readmemh("vectors/zetas.hex",twiddles);
        $readmemh(program_path,program_image);
        repeat(3) @(negedge clk);
        reset=0;
        @(negedge clk);
        for (request_no=0;request_no<4;request_no=request_no+1) begin
            if ($fscanf(plan_fd,"%d %d %d %d %d %d %d %d %d %d %d",
                matrix_seed,vector_no,load_matrix,load_input,load_constants,config_primary,
                config_secondary,parallel_config,live_read,secondary_entry,rewrite_primary)!=11)
                $fatal(1,"incomplete host request %0d",request_no);
            if (!PROGRAMMABLE) begin config_primary=0; config_secondary=0; end
            $readmemh($sformatf("vectors/matrix-%0d.hex",matrix_seed),matrix);
            $readmemh($sformatf("vectors/expected-%0d.hex",matrix_seed),gold);
            written=0; streamed=0; requested=0; returned=0;
            first_load=-1; core_start=-1; first_response=-1;
            last_write=-1; last_stream=-1; last_response=-1;
            cfg_count=0; read_count=0; shared_edges=0; cfg_i=0;
            forwards=0; inverses=0; macs=0; stores=0;
            for (region=0;region<3;region=region+1) load_count[region]=0;
            tracking=1;
            read_from_stream=live_read;
            batch4=secondary_entry && !rewrite_primary;
            for (region=0;region<3;region=region+1) begin
                case (region)
                    0: n=load_matrix ? MATRIX_WORDS : 0;
                    1: n=load_input ? INPUT_WORDS : 0;
                    2: n=load_constants ? 256 : 0;
                endcase
                for (i=0;i<n;i=i+1) begin
                    if (load_ready!==1) $fatal(1,"parent not ready for request");
                    load_valid=1; load_kind=region; load_addr=i;
                    case (region)
                        0: load_data=matrix[i];
                        1: load_data=inputs[vector_no*INPUT_WORDS+i];
                        2: load_data=twiddles[i];
                    endcase
                    cfg_we=0;
                    if (parallel_config && cfg_i<config_primary+config_secondary) begin
                        drive_config(cfg_i);
                        cfg_i=cfg_i+1;
                    end
                    @(negedge clk);
                end
            end
            load_valid=0; cfg_we=0;
            for (i=cfg_i;i<config_primary+config_secondary;i=i+1) begin
                drive_config(i);
                @(negedge clk);
            end
            cfg_we=0; start=1;
            @(negedge clk); start=0;
            if (!read_from_stream) begin
                while (!(&streamed)) @(negedge clk);
                scan=1;
                for (i=0;i<OUTPUT_WORDS;i=i+1) begin
                    scan_address=i;
                    @(negedge clk);
                end
                scan=0;
            end
            while (read_count<OUTPUT_WORDS) @(negedge clk);
            if (!(&written) || !(&streamed) || !(&requested) || !(&returned) ||
                complete!==1 || load_ready!==1 || core_start<0 || first_load<0 || last_stream!=last_write+1)
                $fatal(1,"request did not finish correctly");
            if (request_no==0) overall_first=first_load;
            else if (first_load!=previous_end+1) $fatal(1,"gap between measured requests");
            previous_end=last_response;
            $display("REQUEST %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                request_no,load_count[0],load_count[1],load_count[2],cfg_count,shared_edges,
                last_write-core_start+1,first_response-first_load+1,last_stream-first_load+1,
                last_response-first_load+1,read_count,forwards,inverses,macs,stores);
        end
        $display("SEQUENCE_PASS %0d",previous_end-overall_first+1);
        $fclose(plan_fd);
        $finish;
    end
endmodule
`default_nettype wire
