"""Two purchases checked at the same moment must not both spend the same daily budget."""

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.engine as engine
from app import models, schemas
from app.database import Base


@pytest.fixture
def sessions(tmp_path):
    """A database file, so that each session has its own connection as in production."""
    db_engine = create_engine(f"sqlite:///{tmp_path / 'race.db'}")
    Base.metadata.create_all(db_engine)
    make = sessionmaker(bind=db_engine, autoflush=False)
    with make() as db:
        db.add(models.Agent(
            id="AGT-RACE", name="Agent", owner_id="USR", max_transaction=5000, daily_limit=5000,
            allowed_categories=["sports"], blocked_categories=[], requires_approval_above=0,
            last_reset_date=date.today().isoformat(),
        ))
        db.add(models.Merchant(id="MER-RACE", name="Store", category="sports", risk_score=5))
        db.commit()
    yield make
    db_engine.dispose()


def _request():
    return schemas.TransactionEvaluateRequest(
        agent_id="AGT-RACE", merchant_id="MER-RACE", amount=3000,
        category="sports", product="Shoes", user_intent="Buy shoes",
    )


def test_purchase_approved_during_the_llm_check_counts_towards_the_budget(sessions, monkeypatch):
    monkeypatch.setattr(engine, "score_transaction", lambda features: (5.0, 1.0))
    other = []

    def slow_llm(**kwargs):
        if not other:  # while the first purchase waits for the LLM, a second one is fully processed
            other.append(None)
            with sessions() as db:
                other[0] = engine.evaluate(_request(), db, execute_payment=False)
        return 0.95, "ok", 1.0, True

    monkeypatch.setattr(engine, "match_intent", slow_llm)
    with sessions() as db:
        first = engine.evaluate(_request(), db, execute_payment=False)

    assert other[0].decision == schemas.Decision.ALLOW
    assert first.decision == schemas.Decision.BLOCK
    with sessions() as db:
        assert db.get(models.Agent, "AGT-RACE").daily_spent == 3000
        assert db.query(models.Transaction).filter_by(decision="ALLOW").count() == 1
