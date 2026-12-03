// For a canonical residue x = 256*h + r, choose t = -r modulo 256.
// Then (x + t*q)/256 is canonical and q = 256*(2^15 - 2^5) + 1.
function automatic [22:0] normalize_256(input [22:0] x);
    reg [7:0] t;
    reg [22:0] multiple;
    begin
        t = 8'd0 - x[7:0];
        multiple = {t, 15'd0} - {10'd0, t, 5'd0};
        normalize_256 = {8'd0, x[22:8]} + multiple + {22'd0, |x[7:0]};
    end
endfunction
