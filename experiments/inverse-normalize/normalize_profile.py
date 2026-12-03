"""Build a small, guarded overlay on the released datapath and expose its source."""

from pathlib import Path
import shutil


HERE = Path(__file__).resolve().parent


def configure_deferred(work):
    source = work / "datapath.sv"
    text = source.read_text(encoding="ascii")
    replacements = (
        ("module mldsa_datapath (", "module mldsa_datapath #(parameter DEFER_INV_SCALE=1) ("),
        ("(x_round == 7 && !x_inverse)", "(x_round == 7 && (DEFER_INV_SCALE || !x_inverse))"),
        ("if (x_round == 7) x_scale <= 1;", "if (x_round == 7) x_scale <= !DEFER_INV_SCALE;"),
        ("    always @(posedge clk) begin\n        st_done <= 0;",
         '    `include "deferred_store.svh"\n\n    always @(posedge clk) begin\n        st_done <= 0;'),
        ("if (s_valid_q) begin", "if (s_write_valid) begin"),
        ("output_words[{s_bank, s_index_q}] <= acc_q0[s_bank];",
         "output_words[{s_bank, s_write_index}] <= s_write_word;"),
        ("out_index <= s_index_q;", "out_index <= s_write_index;"),
        ("out_data <= {9'd0, acc_q0[s_bank]};", "out_data <= {9'd0, s_write_word};"),
        ("if (s_index_q == 255) begin", "if (s_write_index == 255) begin"),
    )
    for old, new in replacements:
        if text.count(old) != 1:
            raise ValueError(f"Datapath source changed near {old!r}; review the normalization overlay")
        text = text.replace(old, new)
    source.write_bytes(text.encode("ascii"))
    shutil.copyfile(HERE / "deferred_store.svh", work / "deferred_store.svh")
