import pytest

from services import paths
from services.playbook_registry.registry import PlaybookError, PlaybookRegistry

VALID_YAML = """
id: test_playbook_v1
kind: payment_terms
description: a test playbook
flow:
  opening:
    script: nlu/interpret.j2
    tone: collaborative
  argumentation_models:
    - id: working_capital_mutual_benefit
  concession_strategy:
    type: time_decay
    curve_exponent: 3.0
    min_acceptable_utility: 0.35
  meso:
    enabled: true
    options_per_round: 3
  escalation:
    triggers:
      - supplier_requests_human
      - sentiment_below: -0.6
      - round_exceeds: 12
  closing:
    contract_template: payment_terms_amendment_v2.md
"""


def test_loads_real_playbooks_dir():
    registry = PlaybookRegistry(paths.PLAYBOOKS_DIR)
    assert "payment_terms_v1" in registry.ids()
    playbook = registry.get("payment_terms_v1")
    assert playbook.kind.value == "payment_terms"


def test_unknown_playbook_id_raises():
    registry = PlaybookRegistry(paths.PLAYBOOKS_DIR)
    with pytest.raises(PlaybookError):
        registry.get("does-not-exist")


def test_valid_playbook_parses_escalation_triggers(tmp_path):
    (tmp_path / "test.yaml").write_text(VALID_YAML)
    registry = PlaybookRegistry(tmp_path)
    playbook = registry.get("test_playbook_v1")
    assert "supplier_requests_human" in playbook.escalation.flags
    assert playbook.escalation.sentiment_below == -0.6
    assert playbook.escalation.round_exceeds == 12
    assert playbook.concession.min_acceptable_utility == 0.35


def test_duplicate_playbook_id_raises(tmp_path):
    (tmp_path / "a.yaml").write_text(VALID_YAML)
    (tmp_path / "b.yaml").write_text(VALID_YAML)
    with pytest.raises(PlaybookError, match="duplicate playbook id"):
        PlaybookRegistry(tmp_path)


def test_missing_required_field_raises(tmp_path):
    bad = VALID_YAML.replace("min_acceptable_utility: 0.35", "")
    (tmp_path / "bad.yaml").write_text(bad)
    with pytest.raises(PlaybookError, match="invalid playbook"):
        PlaybookRegistry(tmp_path)


def test_unknown_escalation_trigger_key_raises(tmp_path):
    bad = VALID_YAML.replace(
        "- round_exceeds: 12", "- round_exceeds: 12\n      - bogus_trigger: 1")
    (tmp_path / "bad.yaml").write_text(bad)
    with pytest.raises(PlaybookError):
        PlaybookRegistry(tmp_path)


def test_no_yaml_files_is_empty_registry(tmp_path):
    registry = PlaybookRegistry(tmp_path)
    assert registry.ids() == []
