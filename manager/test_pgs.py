import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from pgs import clean_ocr_text, convert, frames, recognize, rle


class PGSTests(unittest.TestCase):
    def test_colored_and_transparent_runs_and_line_end(self):
        self.assertEqual(rle(bytes([1, 0, 0x82, 2, 0, 1, 0, 0]), 4, 1), bytes([1, 2, 2, 0]))

    def test_truncation_and_dimension_limits(self):
        with self.assertRaises(ValueError):
            rle(b"\1", 2, 2)
        with self.assertRaises(ValueError):
            rle(b"\1", 100000, 100000)
        with self.assertRaises(ValueError):
            rle(bytes([0, 0x85, 1]), 4, 1)

    def test_packets_have_bounded_lengths_and_palettes(self):
        def packet(kind, payload, seconds):
            return b"PG" + struct.pack(">IIBH", int(seconds * 90000), 0, kind, len(payload)) + payload
        pcs = b"\0\x20\0\x20\0\0\1\x80\0\0\1" + b"\0\1\0\0\0\0\0\0"
        palette = bytes([0, 0, 0, 0, 128, 128, 0, 1, 255, 128, 128, 255])
        obj = b"\0\1\0\xc0\0\0\x08\0\2\0\2" + bytes([1, 1, 1, 1])
        clear = b"\0\x20\0\x20\0\0\2\0\0\0\0"
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "sub.sup"
            path.write_bytes(packet(0x16, pcs, 1) + packet(0x14, palette, 1) + packet(0x15, obj, 1) + packet(0x80, b"", 1)
                             + packet(0x16, clear, 3) + packet(0x80, b"", 3))
            result = list(frames(path))
            self.assertEqual([t for t, _ in result], [1, 3])
            self.assertIsNotNone(result[0][1])
            self.assertIsNone(result[1][1])

    def test_recognize_handles_unbalanced_quotes_without_tsv_leakage(self):
        from PIL import Image
        from types import SimpleNamespace
        tsv = "\n".join([
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
            "4\t1\t1\t1\t1\t0\t10\t10\t400\t40\t-1\t",
            "5\t1\t1\t1\t1\t1\t10\t10\t80\t40\t95.5\t\"What's",
            "5\t1\t1\t1\t1\t2\t100\t10\t120\t40\t94.2\thappening?",
            "5\t1\t1\t1\t2\t1\t10\t60\t30\t40\t92.0\t|",
            "5\t1\t1\t1\t2\t2\t50\t60\t90\t40\t0\tlove",
            "5\t1\t1\t1\t2\t3\t150\t60\t90\t40\t95.0\tyou.\"",
        ]).encode("utf-8")
        result = SimpleNamespace(returncode=0, stdout=tsv)
        with patch("pgs.subprocess.run", return_value=result):
            text, conf = recognize(Image.new("L", (10, 10), 255), "en")
        self.assertNotIn("\t", text)
        self.assertNotIn("94.2", text)
        self.assertEqual(text, "\"What's happening?\\NI love you.\"")
        self.assertGreater(conf, 90)

    def test_clean_ocr_text_repairs_pipes_and_english_contractions_without_hurting_other_languages(self):
        self.assertEqual(clean_ocr_text("And | tell you what", "en"), "And I tell you what")
        self.assertEqual(clean_ocr_text("| love you.", "en"), "I love you.")
        self.assertEqual(clean_ocr_text("Hello. |am ready.", "en"), "Hello. I am ready.")
        self.assertEqual(clean_ocr_text("-Aunt |nes?", "en"), "-Aunt Ines?")
        self.assertEqual(clean_ocr_text("-l'll take you and l'm ready.", "en"), "-I'll take you and I'm ready.")
        self.assertEqual(clean_ocr_text("''Wait,'' she said.", "en"), "\"Wait,\" she said.")
        self.assertEqual(clean_ocr_text("l'amour est beau", "fr"), "l'amour est beau")
        self.assertEqual(clean_ocr_text("l'm raw", ""), "l'm raw")
        self.assertEqual(clean_ocr_text("l'm raw", "invalid-xx"), "l'm raw")
        self.assertEqual(clean_ocr_text("|sso é incrível.", "pt-PT"), "Isso é incrível.")
        self.assertEqual(clean_ocr_text("Valor | Unidade", "pt-PT"), "Valor | Unidade")
        self.assertEqual(clean_ocr_text("|Unidade", "pt-PT"), "|Unidade")
        self.assertEqual(clean_ocr_text("Value | Unit", "en"), "Value | Unit")

    def test_convert_polishes_ocr_output_and_enforces_invariants(self):
        from PIL import Image
        from types import SimpleNamespace
        img1 = Image.new("L", (4, 4), 10)
        img2 = Image.new("L", (4, 4), 20)
        tsv1 = b"level\tblock_num\tpar_num\tline_num\tconf\ttext\n5\t1\t1\t1\t95\t|\n5\t1\t1\t1\t95\tlove\n5\t1\t1\t1\t95\tyou.\n"
        tsv2 = b"level\tblock_num\tpar_num\tline_num\tconf\ttext\n5\t1\t1\t1\t94\tAnd\n5\t1\t1\t1\t94\t|\n5\t1\t1\t1\t94\tthink\n5\t1\t1\t1\t94\twe\n5\t1\t1\t1\t94\tshould\n5\t1\t1\t1\t94\tgo\n5\t1\t1\t1\t94\tright\n5\t1\t1\t1\t94\tnow\n5\t1\t1\t1\t94\tbecause\n5\t1\t1\t1\t94\tit\n5\t1\t1\t1\t94\tis\n5\t1\t1\t1\t94\tlate.\n"
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / "ocr.srt"
            with patch("pgs.frames", return_value=[(1.0, img1), (1.3, img2), (10.5, None)]), \
                 patch("pgs.subprocess.run", side_effect=[SimpleNamespace(returncode=0, stdout=tsv1), SimpleNamespace(returncode=0, stdout=tsv2)]):
                metrics = convert(Path(root) / "in.sup", out, "en", 20.0)
            self.assertEqual(metrics["cues"], 2)
            saved = out.read_text(encoding="utf-8")
            self.assertNotIn("|", saved)
            self.assertIn("I love you.", saved)
            self.assertNotIn("\t", saved)


if __name__ == "__main__":
    unittest.main()
