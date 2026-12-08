import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_03_final_integrity import write_derived
from src.data.camels_spatial_support import component_areas, regional_gauge_records


def polygon_file(shell, hole):
    points = shell + hole
    data = struct.pack("<i4d4i", 5, 0, 0, 0, 0, 2, len(points), 0, len(shell))
    data += b"".join(struct.pack("<2d", *point) for point in points)
    header = bytearray(100)
    struct.pack_into(">i", header, 0, 9994)
    struct.pack_into(">i", header, 24, (len(header) + 8 + len(data)) // 2)
    return bytes(header) + struct.pack(">2i", 1, len(data) // 2) + data


class FinalIntegrityTests(unittest.TestCase):
    def test_signed_ring_area_preserves_hole_at_large_eastings(self):
        outer = [(3_000_000, 0), (3_000_000, 1000), (3_001_000, 1000), (3_001_000, 0), (3_000_000, 0)]
        hole = [(3_000_200, 200), (3_000_600, 200), (3_000_600, 600), (3_000_200, 600), (3_000_200, 200)]
        self.assertEqual(list(component_areas(polygon_file(outer, hole), 1, {0: "00123456"})),
                         [("00123456", 0.84)])

    def test_dbf_only_selects_exact_authorized_ids_and_preserves_ordinals(self):
        header = bytearray(65)
        struct.pack_into("<IHH", header, 4, 3, 65, 9)
        header[32:38] = b"GAGEID"
        header[43], header[48], header[64] = ord("C"), 8, 13
        records = b" 00600000*00123456 00123456"
        self.assertEqual(regional_gauge_records(bytes(header) + records, {"00123456"}), (3, {2: "00123456"}))

    def test_appending_static_fields_preserves_old_csv_bytes(self):
        original = b'gauge_id,date_label,target\n00123456,2000-01-01,"4.00"\n'
        expected = (b'gauge_id,date_label,target,elev_mean,slope_mean\n'
                    b'00123456,2000-01-01,"4.00",25.40,2.340\n')
        with tempfile.TemporaryDirectory() as directory:
            source, destination = (Path(directory) / f"rows{i}.csv" for i in (0, 1))
            source.write_bytes(original)
            write_derived(source, destination, {"00123456": {"elev_mean": "25.40", "slope_mean": "2.340"}})
            self.assertEqual(destination.read_bytes(), expected)
            self.assertEqual(source.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
