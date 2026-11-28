"""Exercise rule evidence, boundary conditions, and YAML pack behavior."""

import datetime as dt
from pathlib import Path

import pytest

from ledgerlint.generator import generate
from ledgerlint.models import Direction, Finding, Line, Voucher
from ledgerlint.rules.engine import RulePack, load_rule_pack, run_rules


@pytest.fixture(scope="module")
def pack() -> RulePack:
    """Provide the immutable default rule pack."""
    return load_rule_pack()[0]


def _line(code: str, direction: Direction, amount: int) -> Line:
    return Line(account_code=code, direction=direction, amount=amount, memo="Synthetic")


def _voucher(
    voucher_id: str = "V1",
    *,
    date: dt.date = dt.date(2024, 2, 1),
    period: str = "2024-02",
    invoice_no: str | None = None,
    lines: list[Line] | None = None,
    tax_rate_bp: int | None = None,
    tax_amount: int | None = None,
) -> Voucher:
    return Voucher(
        voucher_id=voucher_id,
        date=date,
        period=period,
        invoice_no=invoice_no,
        lines=lines
        if lines is not None
        else [_line("1001", "D", 1), _line("1002", "C", 1)],
        tax_rate_bp=tax_rate_bp,
        tax_amount=tax_amount,
    )


def _tax_voucher(vat_code: str, *, actual_tax: int) -> Voucher:
    if vat_code == "222102":
        base_code, base_side, settlement_side = "6001", "C", "D"
    else:
        base_code, base_side, settlement_side = "1405", "D", "C"
    # Use a split base and a posting distinct from the metadata: E02 compares tax_amount.
    return _voucher(
        tax_rate_bp=100,
        tax_amount=actual_tax,
        lines=[
            _line(base_code, base_side, 100),
            _line(base_code, base_side, 50),
            _line(vat_code, base_side, 9),
            _line("1002", settlement_side, 159),
        ],
    )


def _for_code(pack: RulePack, code: str, *vouchers: Voucher) -> list[Finding]:
    return [f for f in run_rules(vouchers, pack) if f.error_code == code]


def _write_yaml(tmp_path: Path, content: str, name: str = "pack.yaml") -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def test_balance(pack: RulePack) -> None:
    """A one-fen imbalance is detected even above the exact float range."""
    large = 2**53
    balanced = _voucher(lines=[_line("1001", "D", large), _line("1002", "C", large)])
    unbalanced = _voucher(
        lines=[_line("1001", "D", large), _line("1002", "C", large + 1)]
    )
    assert run_rules([balanced], pack) == []
    (finding,) = run_rules([unbalanced], pack)
    assert (
        finding.voucher_id,
        finding.rule_id,
        finding.error_code,
        finding.severity,
    ) == (
        "V1",
        "UNBALANCED_ENTRY",
        "E01",
        "error",
    )
    assert finding.evidence == {
        "debit_fen": large,
        "credit_fen": large + 1,
        "difference_fen": -1,
    }


def test_balance_reports_a_voucher_with_no_lines(pack: RulePack) -> None:
    """An empty voucher is valid model input but gets exactly one E01 finding."""
    (finding,) = run_rules([_voucher(lines=[])], pack)
    assert (finding.error_code, finding.evidence) == ("E01", {"line_count": 0})


@pytest.mark.parametrize("vat_code", ["222102", "222101"])
@pytest.mark.parametrize(
    ("actual_tax", "flagged"),
    [(2, False), (1, False), (3, False), (0, True), (4, True)],
)
def test_tax_half_up_and_inclusive_tolerance(
    pack: RulePack, vat_code: str, actual_tax: int, flagged: bool
) -> None:
    """A 1.5-fen tie rounds to 2; deviations up to one fen are accepted on both sides."""
    voucher = _tax_voucher(vat_code, actual_tax=actual_tax)
    findings = run_rules([voucher], pack)
    if not flagged:
        assert findings == []
        return
    (finding,) = findings
    assert finding.error_code == "E02"
    assert finding.evidence == {
        "vat_account_code": vat_code,
        "base_account_codes": ["6001" if vat_code == "222102" else "1405"],
        "base_direction": "C" if vat_code == "222102" else "D",
        "base_fen": 150,
        "tax_rate_bp": 100,
        "expected_tax_fen": 2,
        "actual_tax_fen": actual_tax,
        "difference_fen": actual_tax - 2,
        "tolerance_fen": 1,
        "rounding_mode": "half_up",
    }


def test_tax_inapplicable_without_metadata_or_vat(pack: RulePack) -> None:
    """E02 skips a missing rate or amount, or a voucher without a VAT posting."""
    taxable = _tax_voucher("222102", actual_tax=500)
    assert (
        _for_code(
            pack,
            "E02",
            taxable.model_copy(update={"tax_rate_bp": None}),
            taxable.model_copy(update={"tax_amount": None}),
            _voucher(tax_rate_bp=100, tax_amount=500),
        )
        == []
    )


@pytest.mark.parametrize(
    (
        "code",
        "base_side",
        "vat_code",
        "settlement_code",
        "settlement_side",
        "rate",
        "tax",
    ),
    [
        ("6051", "C", "222102", "1122", "D", 600, 6_000),
        ("1403", "D", "222101", "2202", "C", 1300, 13_000),
    ],
)
def test_tax_for_other_revenue_and_raw_materials(
    pack: RulePack,
    code: str,
    base_side: Direction,
    vat_code: str,
    settlement_code: str,
    settlement_side: Direction,
    rate: int,
    tax: int,
) -> None:
    """Both alternate accounts pass correct tax and report incorrect tax."""
    base = 100_000
    voucher = _voucher(
        tax_rate_bp=rate,
        tax_amount=tax,
        lines=[
            _line(code, base_side, base),
            _line(vat_code, base_side, tax),
            _line(settlement_code, settlement_side, base + tax),
        ],
    )
    assert run_rules([voucher], pack) == []
    voucher.tax_amount = tax + 2
    (finding,) = run_rules([voucher], pack)
    assert finding.error_code == "E02"
    assert finding.evidence["base_account_codes"] == [code]
    assert finding.evidence["base_fen"] == base
    assert finding.evidence["expected_tax_fen"] == tax
    assert finding.evidence["difference_fen"] == 2


@pytest.mark.parametrize(
    ("vat_code", "side", "base_codes", "excluded"),
    [
        (
            "222102",
            "C",
            ("6051", "6001"),
            [_line("2202", "C", 100), _line("9999", "C", 100)],
        ),
        (
            "222101",
            "D",
            ("1601", "1403"),
            [_line("222101", "D", 100), _line("6602", "C", 100)],
        ),
    ],
)
def test_tax_combines_eligible_base_accounts(
    pack: RulePack,
    vat_code: str,
    side: Direction,
    base_codes: tuple[str, str],
    excluded: list[Line],
) -> None:
    """Evidence includes each eligible account and excludes unrelated postings."""
    voucher = _voucher(
        tax_rate_bp=1000,
        tax_amount=0,
        lines=[
            *[_line(code, side, 100) for code in base_codes],
            _line(vat_code, side, 20),
            *excluded,
        ],
    )
    (finding,) = _for_code(pack, "E02", voucher)
    assert finding.evidence["base_account_codes"] == sorted(base_codes)
    assert finding.evidence["base_fen"] == 200
    assert finding.evidence["expected_tax_fen"] == 20


def test_tax_excludes_wrong_side_and_uses_output_for_mixed_vat(pack: RulePack) -> None:
    """Only matching account and direction count; output VAT wins on mixed postings."""
    voucher = _tax_voucher("222102", actual_tax=4)
    voucher.lines.extend(
        [_line("6001", "D", 5_000), _line("222101", "D", 60), _line("1405", "D", 400)]
    )
    (finding,) = _for_code(pack, "E02", voucher)
    assert finding.evidence["base_fen"] == 150
    assert finding.evidence["vat_account_code"] == "222102"


def test_duplicate_invoice(pack: RulePack) -> None:
    """All occurrences are flagged, but unique and null invoice numbers are not."""
    first = _voucher("V1", invoice_no="SYN-1")
    second = _voucher("V2", invoice_no="SYN-1")
    third = _voucher(
        "V3", invoice_no="SYN-1", date=dt.date(2024, 3, 1), period="2024-03"
    )
    others = [_voucher("V4", invoice_no="syn-1"), _voucher("V5"), _voucher("V6")]
    assert run_rules([first, *others], pack) == []
    pair = run_rules([second, *others, first], pack)
    assert [f.voucher_id for f in pair] == ["V2", "V1"]
    pair_evidence = {
        "invoice_no": "SYN-1",
        "voucher_count": 2,
        "voucher_ids": ["V1", "V2"],
    }
    assert all(f.evidence == pair_evidence for f in pair)
    triple = run_rules(iter([third, first, *others, second]), pack)
    assert [(f.voucher_id, f.error_code) for f in triple] == [
        ("V3", "E03"),
        ("V1", "E03"),
        ("V2", "E03"),
    ]
    triple_evidence = {
        "invoice_no": "SYN-1",
        "voucher_count": 3,
        "voucher_ids": ["V1", "V2", "V3"],
    }
    assert all(f.evidence == triple_evidence for f in triple)


def test_duplicate_invoice_ignores_blank_values(pack: RulePack) -> None:
    """Blank values are ignored without trimming meaningful invoice numbers."""
    values = ["", "", " \t", " \t", "SYN-1", " SYN-1 "]
    vouchers = [
        _voucher(f"V{index}", invoice_no=value) for index, value in enumerate(values)
    ]
    assert [voucher.invoice_no for voucher in vouchers] == values
    assert run_rules(vouchers, pack) == []


def test_period_boundaries(pack: RulePack) -> None:
    """Both endpoints of leap February pass; the neighboring dates do not."""
    assert run_rules([_voucher(), _voucher(date=dt.date(2024, 2, 29))], pack) == []
    findings = run_rules(
        [_voucher(date=dt.date(2024, 1, 31)), _voucher(date=dt.date(2024, 3, 1))], pack
    )
    assert [f.error_code for f in findings] == ["E04", "E04"]
    assert [f.evidence for f in findings] == [
        {"date": "2024-01-31", "period": "2024-02", "date_period": "2024-01"},
        {"date": "2024-03-01", "period": "2024-02", "date_period": "2024-03"},
    ]


@pytest.mark.parametrize(
    ("posted", "period", "date_period"),
    [("2023-02-15", "2024-02", "2023-02"), ("2024-12-31", "2025-01", "2024-12")],
)
def test_period_rejects_a_different_calendar_year(
    pack: RulePack, posted: str, period: str, date_period: str
) -> None:
    """A period must match the year as well as the month."""
    voucher = _voucher(date=dt.date.fromisoformat(posted), period=period)
    (finding,) = run_rules([voucher], pack)
    assert finding.error_code == "E04"
    assert finding.evidence == {
        "date": posted,
        "period": period,
        "date_period": date_period,
    }


def test_account_direction(pack: RulePack) -> None:
    """Off-side revenue and expense lines fail, unlike legitimate settlements."""
    payment = _voucher(lines=[_line("2202", "D", 50), _line("1002", "C", 50)])
    regular = _voucher(lines=[_line("6601", "D", 1), _line("6051", "C", 1)])
    unknown = _voucher(lines=[_line("9999", "C", 1), _line("9999", "D", 1)])
    assert run_rules([payment, regular, unknown], pack) == []

    reversed_postings = _voucher(lines=[_line("6601", "C", 1), _line("6051", "D", 1)])
    (finding,) = run_rules([reversed_postings], pack)
    assert finding.error_code == "E05"
    assert finding.evidence["lines"] == [
        {
            "line_index": 0,
            "account_code": "6601",
            "account_type": "expense",
            "actual_direction": "C",
            "expected_direction": "D",
            "amount_fen": 1,
        },
        {
            "line_index": 1,
            "account_code": "6051",
            "account_type": "revenue",
            "actual_direction": "D",
            "expected_direction": "C",
            "amount_fen": 1,
        },
    ]


def test_generated_data_and_advisory_behavior(pack: RulePack) -> None:
    """Generated labels match one-for-one, and rule runs leave inputs intact."""
    clean = generate(1_000, seed=112, error_rate=0, months=15)
    assert run_rules(clean.vouchers, pack) == []
    injected = generate(2_000, seed=487, error_rate=0.1, months=4)
    before = [v.model_dump_json() for v in injected.vouchers]
    findings = run_rules(injected.vouchers, pack)
    assert {f.error_code for f in findings} == {"E01", "E02", "E03", "E04", "E05"}
    assert sorted((f.voucher_id, f.error_code) for f in findings) == sorted(
        injected.labels
    )
    assert [v.model_dump_json() for v in injected.vouchers] == before
    assert run_rules([], pack) == []


def test_default_effective_pack() -> None:
    """Pin every ordered default rule setting and the canonical pack hash."""
    pack, pack_hash = load_rule_pack()
    assert pack.model_dump(mode="json") == {
        "version": 1,
        "rules": [
            {
                "id": "UNBALANCED_ENTRY",
                "error_code": "E01",
                "enabled": True,
                "severity": "error",
                "params": {},
            },
            {
                "id": "TAX_MISCALC",
                "error_code": "E02",
                "enabled": True,
                "severity": "error",
                "params": {"tolerance_fen": 1, "rounding_mode": "half_up"},
            },
            {
                "id": "DUPLICATE_INVOICE",
                "error_code": "E03",
                "enabled": True,
                "severity": "error",
                "params": {},
            },
            {
                "id": "DATE_OUT_OF_PERIOD",
                "error_code": "E04",
                "enabled": True,
                "severity": "error",
                "params": {},
            },
            {
                "id": "ACCOUNT_DIRECTION",
                "error_code": "E05",
                "enabled": True,
                "severity": "error",
                "params": {},
            },
            {
                "id": "REPEATED_ENTRY",
                "error_code": "E06",
                "enabled": False,
                "severity": "warn",
                "params": {"window_days": 31},
            },
            {
                "id": "AMOUNT_OUTLIER",
                "error_code": "E07",
                "enabled": False,
                "severity": "warn",
                "params": {"k": 2, "min_history": 8},
            },
        ],
    }
    assert (
        pack_hash == "02489529bba404b51f3f8d78d23ff0b4b0f7f7065654c0a2ee5ea8f608b7a8a7"
    )


_SINGLE_FIELD_OVERRIDES = {
    "params": "params: {tolerance_fen: 0}",
    "severity": "severity: warn",
    "enabled": "enabled: false",
}


@pytest.mark.parametrize("field", tuple(_SINGLE_FIELD_OVERRIDES))
def test_hash_changes_for_each_override_field(tmp_path: Path, field: str) -> None:
    """Each single-field override changes the hash independently of the others."""
    _, default_hash = load_rule_pack()
    hashes: dict[str, str] = {}
    for name, change in _SINGLE_FIELD_OVERRIDES.items():
        path = _write_yaml(
            tmp_path, f"rules: [{{id: TAX_MISCALC, {change}}}]", f"{name}.yaml"
        )
        _, hashes[name] = load_rule_pack(override_path=path)

    assert hashes[field] != default_hash
    assert all(hashes[field] != hashes[name] for name in hashes if name != field)


def test_overrides_and_effective_hash(tmp_path: Path) -> None:
    """Merge only requested settings and fingerprint the effective content, not the YAML."""
    base, base_hash = load_rule_pack()
    assert base.version == 1
    assert len(base_hash) == 64

    override = _write_yaml(
        tmp_path,
        """rules:
  - id: TAX_MISCALC
    severity: warn
    params:
      tolerance_fen: 0
  - id: DATE_OUT_OF_PERIOD
    enabled: false
""",
    )
    effective, hash_value = load_rule_pack(override_path=str(override))
    assert [rule.id for rule in effective.rules] == [rule.id for rule in base.rules]
    assert hash_value != base_hash
    voucher = _tax_voucher("222102", actual_tax=3).model_copy(
        update={"period": "2024-03"}
    )
    (original,) = run_rules([voucher], base)
    assert original.error_code == "E04"
    (changed,) = run_rules([voucher], effective)
    assert (changed.error_code, changed.severity) == ("E02", "warn")
    assert changed.evidence["tolerance_fen"] == 0
    assert changed.evidence["rounding_mode"] == "half_up"

    reordered = _write_yaml(
        tmp_path,
        """# Different layout and override ordering
rules:
  - {enabled: false, id: DATE_OUT_OF_PERIOD}
  - {params: {rounding_mode: half_up, tolerance_fen: 0}, severity: warn, id: TAX_MISCALC}
""",
        "reordered.yaml",
    )
    noop = _write_yaml(tmp_path, "rules: [{id: TAX_MISCALC}]", "noop.yaml")
    assert load_rule_pack(override_path=reordered) == (effective, hash_value)
    assert load_rule_pack(override_path=noop) == load_rule_pack() == (base, base_hash)


_BALANCE_YAML = "{id: UNBALANCED_ENTRY, error_code: E01, enabled: true, severity: error, params: {}}"


def test_partial_override_preserves_base_enabled_and_severity(tmp_path: Path) -> None:
    """A params-only override preserves base settings that differ from override defaults."""
    base = _write_yaml(
        tmp_path,
        f"""version: 1
rules:
  - {_BALANCE_YAML}
  - id: TAX_MISCALC
    error_code: E02
    enabled: false
    severity: warn
    params: {{tolerance_fen: 1, rounding_mode: half_up}}
""",
    )
    override = _write_yaml(
        tmp_path,
        "rules: [{id: TAX_MISCALC, params: {tolerance_fen: 0}}]",
        "override.yaml",
    )
    effective, _ = load_rule_pack(base, override)
    tax = next(rule for rule in effective.rules if rule.id == "TAX_MISCALC")
    assert tax.enabled is False
    assert tax.severity == "warn"
    assert tax.params.model_dump() == {"tolerance_fen": 0, "rounding_mode": "half_up"}


def test_explicit_pack_and_version_hash(tmp_path: Path) -> None:
    """An explicit pack can contain only E01, and its version affects its hash."""
    first = _write_yaml(tmp_path, f"version: 1\nrules: [{_BALANCE_YAML}]")
    old, old_hash = load_rule_pack(str(first))
    second = _write_yaml(tmp_path, f"rules: [{_BALANCE_YAML}]\nversion: 2")
    new, new_hash = load_rule_pack(second)
    assert old.version == 1 and new.version == 2
    assert old.rules == new.rules and old_hash != new_hash


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ("rules: [", "Invalid rule pack YAML"),
        ("version: true\nrules: []", "version"),
        ("version: 1\nrules: []", "E01 .* is required"),
        (f"version: 1\nrules: [{_BALANCE_YAML}, {_BALANCE_YAML}]", "duplicate rule id"),
        (_BALANCE_YAML.replace("UNBALANCED_ENTRY", "UNREGISTERED"), "unknown rule id"),
        (_BALANCE_YAML.replace("E01", "E05"), "requires error_code E01"),
        (_BALANCE_YAML.replace("true", "false"), "E01 .* cannot be disabled"),
        (
            _BALANCE_YAML.replace(
                "params: {}", "params: {rounding_mode: half_up, tolerance_fen: 1}"
            ),
            "invalid params for UNBALANCED_ENTRY",
        ),
        (
            _BALANCE_YAML.replace("UNBALANCED_ENTRY", "TAX_MISCALC").replace(
                "E01", "E02"
            ),
            "invalid params for TAX_MISCALC",
        ),
    ],
)
def test_invalid_base_pack(tmp_path: Path, document: str, message: str) -> None:
    """Bad YAML, identity, mandatory-rule, and parameter settings fail during load."""
    if document.startswith("{"):
        document = f"version: 1\nrules: [{document}]"
    path = _write_yaml(tmp_path, document)
    with pytest.raises(ValueError, match=message):
        load_rule_pack(path)


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ("{id: UNBALANCED_ENTRY, enabled: false}", "E01 .* cannot be disabled"),
        ("{id: ACCOUNT_DIRECTION, error_code: E05}", "error_code"),
        ("{id: ACCOUNT_DIRECTION, severity: fatal}", "severity"),
        ("{id: ACCOUNT_DIRECTION, enabled: 'false'}", "enabled"),
        ("{id: ACCOUNT_DIRECTION, enabled: null}", "enabled"),
        ("{id: ACCOUNT_DIRECTION, params: {extra: 1}}", "extra"),
        ("{id: TAX_MISCALC, params: {tolerance_fen: -1}}", "tolerance_fen"),
        ("{id: TAX_MISCALC, params: {tolerance_fen: true}}", "tolerance_fen"),
        ("{id: TAX_MISCALC, params: {rounding_mode: half_even}}", "rounding_mode"),
        ("{id: DOES_NOT_EXIST}", "unknown rule id"),
        ("{id: TAX_MISCALC}, {id: TAX_MISCALC}", "duplicate rule id"),
    ],
)
def test_invalid_overrides(tmp_path: Path, entry: str, message: str) -> None:
    """Overrides cannot change identity or sneak invalid options into the effective pack."""
    path = _write_yaml(tmp_path, f"rules: [{entry}]")
    with pytest.raises(ValueError, match=message):
        load_rule_pack(override_path=path)
