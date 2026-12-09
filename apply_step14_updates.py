"""Apply narrowly scoped Step 14 edits to previously delivered sources.

Run from the repository root. All edits are checked before any file is written.
"""

import re
from pathlib import Path

ROOT = Path("scalability/dataset_generator")
TESTS = Path("scalability/tests")


def replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError(f"Expected exactly one occurrence of {old!r}")
    return source.replace(old, new, 1)


def substitute_once(source: str, pattern: str, replacement: str) -> str:
    result, count = re.subn(pattern, replacement, source)
    if count != 1:
        raise ValueError(f"Expected exactly one match for {pattern!r}; found {count}")
    return result


def records(source: str) -> str:
    source = replace_once(
        source,
        '"sampled_quantile_bin_bytes": 100_000,',
        '"sampled_quantile_bin_bytes": 100_000,\n        "sampled_size_histogram": sampled_histogram.tolist(),',
    )
    source = replace_once(
        source,
        "from scalability.dataset_generator.sizing import estimate_database_bytes",
        "from scalability.dataset_generator.manifest import attachment_manifest_mb\nfrom scalability.dataset_generator.sizing import estimate_database_bytes",
    )
    return replace_once(
        source,
        "        manifest_path = directory / MANIFEST_NAME",
        "        manifest = attachment_manifest_mb(manifest, stats)\n        manifest_path = directory / MANIFEST_NAME",
    )


def validation(source: str) -> str:
    for old, new in (
        ("attachment_collection", "attachment_references_mb"),
        ("attachment_mapping", "attachment_mapping_mb"),
        ("individual_attachment_files", "attachments_mb"),
        ("logical_attachment_volume", "total_attachment_size_mb"),
    ):
        source = replace_once(source, f'"{old}":', f'"{new}":')
    source = replace_once(
        source,
        "        observed_cdf = np.cumsum(",
        '        report.data["statistics"]["conditional_link_theoretical_probabilities"] = {\n            k: float(value) for k, value in enumerate(expected)\n        }\n        observed_cdf = np.cumsum(',
    )
    source = replace_once(
        source,
        "                expected = np.cumsum(probabilities)",
        '                stats["theoretical_probabilities"] = {\n                    minimum + k: float(value) for k, value in enumerate(probabilities)\n                }\n                expected = np.cumsum(probabilities)',
    )
    source = replace_once(
        source,
        '        if name == "sites_per_client" and n:',
        '        if name == "finding_links_per_attachment":\n            stats["theoretical_probabilities"] = report.data["statistics"].get(\n                "conditional_link_theoretical_probabilities", {}\n            )\n        if name == "sites_per_client" and n:',
    )
    source = replace_once(
        source,
        '    report.data["statistics"]["attachment_sizes_mb"] = stats',
        """    size_histogram: dict[float, int] = {}
    for size, frequency in zip(sizes, frequencies, strict=True):
        if frequency:
            key = size / MB
            size_histogram[key] = size_histogram.get(key, 0) + int(frequency)
    report.data["statistics"]["attachment_size_histogram_mb"] = size_histogram
    sampled = manifest.get("sampled_size_histogram")
    if sampled is None:
        report.warn("Sampled attachment size histogram unavailable in legacy manifest")
    elif (isinstance(sampled, list) and len(sampled) == 1000
          and all(type(value) is int and value >= 0 for value in sampled)
          and sum(sampled) == n):
        report.data["statistics"]["sampled_attachment_size_histogram"] = sampled
    else:
        report.require(False, "Invalid sampled attachment size histogram")
    report.data["statistics"]["attachment_sizes_mb"] = stats""",
    )
    # Wrap the legacy volume checks, allowing old manifests to remain readable.
    start = source.index("    for bkey, mkey, size in (")
    end = source.index("    bad_metadata =", start)
    legacy = source[start:end]
    source = (
        source[:start]
        + """    if "total_attachment_size_mb" in manifest:
        for key, size in (("attachment_mapping_mb", mapping_bytes),
                          ("attachment_references_mb", reference_bytes),
                          ("total_attachment_size_mb", logical),
                          ("attachments_mb", logical if config.storage_mode == "real" else 0)):
            report.require(_size_matches(manifest, "", key, size), f"Attachment manifest mismatch: {key}")
    else:
"""
        + "".join(
            "    " + line if line.strip() else line
            for line in legacy.splitlines(keepends=True)
        )
        + source[end:]
    )
    return source


def record_tests(source: str) -> str:
    source = substitute_once(
        source,
        r'assert manifest\["physical_attachment_(?:bytes|mb)"\]\s*==\s*(?:\(\s*)?sum\(e\.actual_size_bytes for e in catalogue\.files\)(?:\s*/\s*1e6)?(?:\s*\))?',
        'assert manifest["attachment_references_mb"] == sum(e.actual_size_bytes for e in catalogue.files) / 1e6\n    assert manifest["attachments_mb"] == 0',
    )
    return substitute_once(
        source,
        r'assert manifest\["logical_(?:bytes|mb)"\]\s*==\s*40\s*\*\s*100000(?:\s*/\s*1e6)?',
        'assert manifest["total_attachment_size_mb"] == 40 * 100000 / 1e6\n    assert manifest["attachments_mb"] == manifest["total_attachment_size_mb"]',
    )


def validation_tests(source: str) -> str:
    start = source.index(
        '    for key in ("mapping", "base_collection", "physical_attachment", "logical"):'
    )
    end = source.index("    manifest_path.write_text", start)
    source = (
        source[:start]
        + """    for old, new in (("mapping", "attachment_mapping_mb"),
                     ("base_collection", "attachment_references_mb"),
                     ("logical", "total_attachment_size_mb")):
        manifest[old + "_bytes"] = round(manifest.pop(new) * 1e6)
    manifest["physical_attachment_bytes"] = round(manifest.pop("attachments_mb") * 1e6) + manifest["base_collection_bytes"]
"""
        + source[end:]
    )
    start = source.index('    if "physical_attachment_bytes" in manifest:')
    end = source.index("    manifest_path.write_text", start)
    source = (
        source[:start]
        + '    manifest["attachments_mb"] = logical / 1e6\n'
        + source[end:]
    )
    return replace_once(
        source, '["logical_attachment_volume"]', '["total_attachment_size_mb"]'
    )


def main() -> None:
    changes = {
        ROOT / "generators/attachments/records.py": records,
        ROOT / "validation.py": validation,
        TESTS / "test_attachment_records.py": record_tests,
        TESTS / "test_validation.py": validation_tests,
    }
    updated = {}
    for path, transform in changes.items():
        try:
            result = transform(path.read_text(encoding="utf-8"))
            compile(result, str(path), "exec")
        except (OSError, ValueError, SyntaxError) as exc:
            raise SystemExit(f"No changes written. {path}: {exc}") from exc
        updated[path] = result
    for path, source in updated.items():
        path.write_text(source, encoding="utf-8")
        print(f"Updated {path}")


if __name__ == "__main__":
    main()
