`timescale 1ns/1ps
// Drive both fixed controllers normally. Compare all pins, including operands
// with issue=0, across gaps, individual blocked lanes, resets and restarts.
module fixed_sequence_tb;
    reg clk=0, reset=1, start=0, batch4=0;
    reg [2:0] ready=0;
    wire [22:0] original, candidate;
    dedicated left(clk,reset,start,batch4,ready,original[22:20],original[19],
                   original[18:17],original[16:14],original[13:12],original[11:9],
                   original[8:6],original[5:4],original[3:1],original[0]);
    dedicated_sequence right(clk,reset,start,batch4,ready,candidate[22:20],candidate[19],
                             candidate[18:17],candidate[16:14],candidate[13:12],
                             candidate[11:9],candidate[8:6],candidate[5:4],
                             candidate[3:1],candidate[0]);
    integer edges=0, checks=0, stalled_edges=0, accepted=0;
    reg [31:0] noise=32'h41c63e6d;
    task check_pins;
        begin
            checks=checks+1;
            if ((^original === 1'bx) || original !== candidate)
                $fatal(1,"control pins differ at edge %0d: abs=%h seq=%h",edges,original,candidate);
        end
    endtask
    task pulse;
        begin
            #1; check_pins;
            clk=1; #1; check_pins;
            clk=0; edges=edges+1;
            noise={noise[30:0],noise[31]^noise[21]^noise[1]^noise[0]};
        end
    endtask
    task launch(input reg mode);
        begin
            // The first bundle is stalled. Its mode must survive deassertion
            // of start and changes to batch4 before it is finally accepted.
            batch4=mode; ready=0; start=1; pulse;
            start=0; batch4=!mode; pulse;
            if (original[0]!==0) $fatal(1,"done remained high during blocked launch");
        end
    endtask
    task run_to_completion(input reg mode);
        integer i, local_edges;
        reg [2:0] wanted;
        begin
            launch(mode); local_edges=0;
            while (!original[0] && local_edges<180000) begin
                batch4=noise[1]; start=noise[2];
                ready=7; #1; check_pins;
                wanted=original[22:20];
                if (wanted!=0) begin
                    // Try each ready mask combinationally. Add a real blocked
                    // clock edge for every subset that cannot accept the bundle.
                    for (i=0;i<8;i=i+1) begin
                        ready=i[2:0]; #1; check_pins;
                        if ((wanted & ~ready)!=0) begin
                            if (original[22:20]!=0) $fatal(1,"partial bundle issued");
                            pulse; stalled_edges=stalled_edges+1;
                        end
                    end
                    ready=7; accepted=accepted+1;
                end else ready=noise[5:3];
                pulse; local_edges=local_edges+1;
            end
            if (!original[0]) $fatal(1,"controller failed to finish");
            start=0;
            repeat (3) begin batch4=!batch4; pulse; end
            if (!original[0]) $fatal(1,"done dropped while idle");
        end
    endtask
    initial begin
        // Establish synchronous reset before checking initially unknown flops.
        #1; clk=1; #1; clk=0; check_pins; reset=0;
        launch(0); reset=1; pulse; reset=0;  // Abort a blocked first packet.
        launch(1); ready=7; pulse; start=0; ready=0; pulse;
        reset=1; pulse; reset=0;             // Abort during a gap or in flight.
        run_to_completion(0);
        run_to_completion(1);
        reset=1; pulse;
        if (original[0]) $fatal(1,"done was not cleared by reset");
        $display("SEQUENCER_PASS checks=%0d edges=%0d bundles=%0d stalled=%0d",
                 checks,edges,accepted,stalled_edges);
        $finish;
    end
endmodule
