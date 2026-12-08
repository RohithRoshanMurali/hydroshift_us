"""Read CAMELS archive metadata and summarize the regional HRU polygon components."""

from collections import defaultdict
from hashlib import sha256
from math import fsum
from struct import iter_unpack, unpack_from

ARCHIVE_ROOT = "basin_dataset_public_v1p2/"


def regional_gauge_records(data, authorized):
    """Return SHP record offsets by DBF record ordinal for the authorized gauges."""
    count, start, width = unpack_from("<IHH", data, 4)
    if count < 1 or start < 33 or start + width * count > len(data):
        raise ValueError("Unexpected regional DBF dimensions.")
    cursor, field_offset = 32, 1
    gauge_field = None
    while cursor < start and data[cursor] != 13:
        name = data[cursor:cursor + 11].split(b"\0", 1)[0]
        field_width = data[cursor + 16]
        if name == b"GAGEID":
            gauge_field = (field_offset, field_width)
        cursor += 32
        field_offset += field_width
    if field_offset != width or gauge_field is None:
        raise ValueError("Regional DBF lacks the expected GAGEID layout.")
    offset, size = gauge_field
    result = {}
    for i in range(count):
        record = start + i * width
        if data[record] == 42:
            continue
        gauge = data[record + offset:record + offset + size].decode("ascii").strip()
        if gauge in authorized:
            result[i] = gauge
    return count, result


def component_areas(data, count, selected):
    """Calculate each selected polygon's signed-ring area in native metre coordinates."""
    if len(data) < 100 or unpack_from(">i", data, 0)[0] != 9994 or unpack_from(">i", data, 24)[0] * 2 != len(data):
        raise ValueError("Unexpected SHP header or byte length.")
    cursor = 100
    for i in range(count):
        if cursor + 8 > len(data):
            raise ValueError("SHP ended before all DBF ordinals were present.")
        ordinal, words = unpack_from(">2i", data, cursor)
        offset, end = cursor + 8, cursor + 8 + words * 2
        if ordinal != i + 1 or words < 2 or end > len(data):
            raise ValueError("Unexpected SHP record ordinal or size.")
        cursor = end
        if i not in selected:
            continue
        if unpack_from("<i", data, offset)[0] not in (5, 15, 25) or end - offset < 44:
            raise ValueError(f"Invalid polygon record for {selected[i]}.")
        part_count, point_count = unpack_from("<2i", data, offset + 36)
        point_offset = offset + 44 + 4 * part_count
        point_end = point_offset + 16 * point_count
        if part_count < 1 or point_count < 4 or point_end > end:
            raise ValueError("Unexpected SHP polygon part or vertex count.")
        parts = [*unpack_from(f"<{part_count}i", data, offset + 44), point_count]
        if parts[0] != 0 or any(b - a < 4 for a, b in zip(parts, parts[1:])):
            raise ValueError("Invalid SHP ring offsets.")
        points = list(iter_unpack("<2d", data[point_offset:point_end]))
        signed = []
        for left, right in zip(parts, parts[1:]):
            ring = points[left:right]
            x0, y0 = ring[0]
            if ring[-1] != ring[0]:
                raise ValueError("Unclosed SHP ring.")
            signed.append(fsum((x - x0) * (v - y0) - (u - x0) * (y - y0) for (x, y), (u, v) in zip(ring, ring[1:])))
        area_km2 = abs(fsum(signed)) / 2_000_000
        if not area_km2 > 0:
            raise ValueError("Polygon has invalid or zero signed-ring area.")
        yield selected[i], area_km2
    if cursor != len(data):
        raise ValueError("SHP record count differs from DBF record count.")


def read_archived_spatial_evidence(bundle, gauges, known_projection):
    """Match historical release records by exact gauge ID and preserve component provenance."""
    station, physical, sources = {}, {}, {}

    def read(name):
        value = bundle.read(name)
        info = bundle.getinfo(name)
        sources[name] = {"bytes": len(value), "zip_crc32": f"{info.CRC:08x}", "sha256": sha256(value).hexdigest()}
        return value

    base = ARCHIVE_ROOT + "basin_metadata/"
    for line in read(base + "gauge_information.txt").decode("ascii").splitlines()[1:]:
        fields = line.split()
        if len(fields) < 6 or fields[1] not in gauges:
            continue
        huc, gauge = fields[:2]
        if gauge in station:
            raise ValueError(f"Duplicate CAMELS station metadata for {gauge}.")
        lat, lon, area = map(float, fields[-3:])
        station[gauge] = {"huc": huc.zfill(2), "station_name": " ".join(fields[2:-3]),
                          "archive_lat": lat, "archive_lon": lon, "archive_station_area_km2": area}
    for line in read(base + "basin_physical_characteristics.txt").decode("ascii").splitlines()[1:]:
        fields = line.split()
        if len(fields) < 6 or fields[1] not in gauges:
            continue
        huc, gauge, area, elevation, slope, _forest = fields
        if gauge in physical or huc.zfill(2) != station[gauge]["huc"]:
            raise ValueError(f"Ambiguous CAMELS physical metadata for {gauge}.")
        physical[gauge] = {"archive_physical_area_km2": float(area), "archive_physical_elev_m": float(elevation),
                           "archive_physical_slope_m_per_km": float(slope)}
    regional = defaultdict(dict)
    prefix = ARCHIVE_ROOT + "shapefiles/merge/Region_"
    for path in sorted(name for name in bundle.namelist() if name.startswith(prefix) and name.endswith(".dbf")):
        dbf = bundle.read(path)
        count, selected = regional_gauge_records(dbf, gauges)
        if not selected:
            continue
        info = bundle.getinfo(path)
        sources[path] = {"bytes": len(dbf), "zip_crc32": f"{info.CRC:08x}", "sha256": sha256(dbf).hexdigest()}
        if read(path[:-4] + ".prj").strip() != known_projection.strip():
            raise ValueError(f"Regional geometry CRS differs from the accepted metre Albers CRS: {path}.")
        for gauge, area in component_areas(read(path[:-4] + ".shp"), count, selected):
            regional[gauge].setdefault(path[:-4] + ".shp", []).append(area)
    if station.keys() != gauges or physical.keys() != gauges or regional.keys() != gauges:
        raise ValueError("Archived CAMELS metadata or regional geometry did not cover the authorized cohort.")
    if any(len(records) != 1 for records in regional.values()):
        raise ValueError("One proposed gauge occurs in more than one regional layer.")
    rows = {}
    for gauge in sorted(gauges):
        layer, areas = next(iter(regional[gauge].items()))
        rows[gauge] = {**station[gauge], **physical[gauge], "regional_hru_member": layer,
                       "regional_hru_record_count": len(areas), "regional_hru_component_area_sum_km2": fsum(areas)}
    return rows, sources
