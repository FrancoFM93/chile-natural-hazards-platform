from dataclasses import replace

import pytest

from source_profiler.profiling import check_boundaries, profile, render_report
from source_profiler.query import parse_datetime


def test_schema_missingness_and_types_from_fixtures(features, query):
    records, summary = profile("usgs", features["usgs"], query)
    assert len(records) == summary["event_count"] == 3
    assert summary["records_with_errors"] == 1
    assert summary["source_fields"]["id"]["types"] == {"integer": 1, "string": 2}
    assert summary["source_fields"]["properties.mag"]["types"] == {"null": 1, "number": 1, "string": 1}
    assert summary["source_fields"]["properties.magType"]["absent"] == 1
    assert summary["source_fields"]["properties.magType"]["blank"] == 1
    assert summary["normalized_fields"]["magnitude_type"]["missing"] == 2
    assert summary["timestamp_ranges"]["occurred_at_utc"] == {
        "min": "2020-01-01T00:00:00.123000Z", "max": "2020-01-01T00:00:01Z",
    }
    assert summary["outside_query"] == []
    assert summary["unchecked_boundaries"]


def test_outside_all_requested_boundaries_are_reported(features, query):
    records, summary = profile("emsc", features["emsc"], query)
    assert len(records) == 2  # Out-of-bounds observations are retained.
    assert summary["outside_query"] == [{
        "source_index": 1, "provider_event_id": "synthetic-emsc-outside",
        "fields": ["occurred_at_utc", "latitude", "longitude", "magnitude"],
    }]
    assert summary["unchecked_boundaries"] == []


@pytest.mark.parametrize("time, latitude, longitude", [
    ("2020-01-01T00:00:00Z", -60, -80),
    ("2020-01-02T00:00:00Z", -15, -60),
])
def test_exact_boundaries_are_inclusive(query, time, latitude, longitude):
    assert check_boundaries({"occurred_at_utc": time, "latitude": latitude, "longitude": longitude, "magnitude": 4.5}, query) == ([], [])


def test_empty_profile(query):
    records, summary = profile("emsc", [], query)
    assert records == []
    assert summary["event_count"] == 0
    assert summary["source_fields"]["properties.depth"]["missing"] == 0
    assert summary["timestamp_ranges"]["occurred_at_utc"] == {"min": None, "max": None}


def test_report_contains_findings(features, query):
    _, summary = profile("emsc", features["emsc"], query)
    summary["capture"] = {"mode": "fixture", "query_provenance": "unverified fixture boundaries", "raw_file": "emsc.raw.json"}
    report = render_report(query, {"emsc": summary})
    for text in ("Counts by provider", "Source fields", "Normalized fields", "Timestamp ranges", "synthetic-emsc-outside", "not matched earthquakes", "lastupdate", "unverified fixture"):
        assert text in report


@pytest.mark.parametrize("changes", [
    {"min_latitude": -100}, {"max_longitude": 190}, {"min_magnitude": float("nan")},
    {"min_longitude": -50}, {"end": parse_datetime("2019-01-01T00:00:00Z")},
])
def test_invalid_query_configuration(query, changes):
    with pytest.raises(ValueError):
        replace(query, **changes)


@pytest.mark.parametrize("provider", ["usgs", "emsc"])
@pytest.mark.parametrize("literal_first", [True, False])
def test_literal_keys_do_not_shadow_nested_fields(features, query, provider, literal_first):
    feature = features[provider][0]
    literal = {"properties.mag": 9, "geometry.coordinates[0]": 0, "$": "label"}
    row = literal | feature if literal_first else feature | literal
    row["geometry"]["coordinates[1]"] = 0

    records, summary = profile(provider, [row], query)

    assert records[0]["magnitude"] == feature["properties"]["mag"]
    assert records[0]["longitude"] == feature["geometry"]["coordinates"][0]
    assert records[0]["latitude"] == feature["geometry"]["coordinates"][1]
    fields = summary["source_fields"]
    assert fields["$"]["types"] == {"object": 1}
    assert fields['["$"]']["types"] == {"string": 1}
    assert fields['["properties.mag"]']["types"] == {"integer": 1}
    assert fields['geometry["coordinates[1]"]']["types"] == {"integer": 1}


def test_literal_key_cannot_supply_missing_required_timestamp(features, query):
    feature = features["usgs"][0]
    feature["properties.time"] = feature["properties"].pop("time")
    feature[""] = {"id": "unrelated"}

    records, summary = profile("usgs", [feature], query)

    assert records[0]["occurred_at_utc"] is None
    assert records[0]["provider_event_id"] == feature["id"]
    assert summary["records_with_errors"] == 1
    assert summary["source_fields"]["properties.time"]["absent"] == 1
    assert summary["source_fields"]['[""].id']["types"] == {"string": 1}


def test_id_profile_keeps_exact_spelling_and_excludes_invalid_ids(features, query):
    ids = ["A", "a", "A", " A", None, " ", 5, "a", "A"]
    rows = [dict(features["usgs"][0], id=value) for value in ids]
    records, summary = profile("usgs", rows, query)

    assert [row["source_index"] for row in records] == list(range(len(ids)))
    assert summary["records_with_errors"] == 3
    assert summary["event_ids"] == {
        "valid_rows": 6,
        "distinct_ids": 3,
        "repeated_ids": [
            {"provider_event_id": "A", "source_indexes": [0, 2, 8]},
            {"provider_event_id": "a", "source_indexes": [1, 7]},
        ],
    }


def test_empty_id_profile(query):
    _, summary = profile("usgs", [], query)
    assert summary["event_ids"] == {"valid_rows": 0, "distinct_ids": 0, "repeated_ids": []}
