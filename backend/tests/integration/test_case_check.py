"""Startup verification against a seeded real database."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.case.check import verify_and_cache, verify_case, main
from app.case.invariants import CaseInvariantError
from app.case.reveal import MatchedReportProof, clear_figures, reveal_figures
from app.case.seed import seed_if_empty


def test_startup_check_succeeds_on_seeded_db(fresh_lab_db, monkeypatch):
    ref_url = fresh_lab_db.url("lab_reference_ro")
    with pytest.raises(CaseInvariantError):  # empty database fails the boot check
        verify_case(ref_url)

    seed_if_empty(fresh_lab_db.url("lab_migrator"))
    clear_figures()
    try:
        figures = verify_and_cache(ref_url)
        assert figures.discrepancy_minor_units > 0
        proof = MatchedReportProof.from_matched_report(
            session_id=uuid4(), report_submission_id=uuid4(), outcome="matched")
        assert reveal_figures(proof) == figures

        monkeypatch.setenv("DB_URL_REFERENCE_RO", ref_url)
        assert main() == 0

        # The app lifespan runs the same check.
        from app.main import create_app
        monkeypatch.setenv("DB_URL_APP", fresh_lab_db.url("lab_app"))
        monkeypatch.setenv("DB_URL_LEARNER_RO", fresh_lab_db.url("lab_learner_ro"))
        monkeypatch.setenv("APP_ENV", "dev")
        from app.config import get_settings
        get_settings.cache_clear()
        clear_figures()
        try:
            with TestClient(create_app()):
                assert reveal_figures(proof) == figures
        finally:
            get_settings.cache_clear()
    finally:
        clear_figures()
