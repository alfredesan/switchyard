"""
Phase 1 vertical slice: OpenWeather ingestion agent.

Fetches one city's current weather, asks an LLM to judge whether the
reading should be promoted or sent for human review, logs that judgment to
decision_ledger regardless of outcome, and routes the record based on the
model's own decision -- not a separately-computed confidence threshold.

This is Loophole 1 (from Day 1) made real: a plain validator can catch
"field is null." It can't tell "-40C in July" apart as "broken sensor"
vs. "this is an Antarctic research station and that's just Tuesday." That
distinction is the actual judgment this agent exists to make.
"""

import json
import os
from datetime import datetime, timezone

import psycopg2
import requests
from openai import OpenAI
from psycopg2.extras import Json

# --- Config --------------------------------------------------------------
# Same pattern as .env.example: real values come from the environment,
# never hardcoded. OPENWEATHER_API_KEY and OPENAI_API_KEY already exist
# from Phase 0 setup.
OPENWEATHER_API_KEY = os.environ["OPENWEATHER_API_KEY"]
OPENAI_API_KEY = os.environ["OPENAI_API_KEY"]

DB_CONFIG = {
    "host": os.environ.get("SWITCHYARD_DB_HOST", "switchyard-db"),  # the docker-compose service name
    "port": os.environ.get("SWITCHYARD_DB_PORT", "5432"),
    "dbname": os.environ.get("SWITCHYARD_DB_NAME", "switchyard"),
    "user": os.environ.get("SWITCHYARD_DB_USER", "switchyard"),
    "password": os.environ["SWITCHYARD_DB_PASSWORD"],
}

CITY = os.environ.get("OPENWEATHER_CITY", "Amsterdam,NL")

# D4: cheap-model-only for v1. Named once here, not scattered through the
# file, so the "future swap" D4 already anticipated is a one-line change.
MODEL_NAME = "gpt-4o-mini"
MODEL_PRICING = {"gpt-4o-mini": {"input": 0.15, "output": 0.60}}  # $ per 1M tokens, verified today

# decision_ledger.decision is CHECK-constrained to 'promote' | 'reject' |
# 'review' (confirmed against 004_decision_ledger.sql) -- that's what
# routes the record now, not a separate confidence cutoff. Confidence
# still gets logged on every row, for D9's Phase 4 eval harness later,
# it just doesn't decide the table anymore.
#
# 'reject' is a real, valid value this table already accepts -- deliberately
# not offered to this agent yet. Matches the original Phase 1 scope: the
# rejected table stays a stub until Phase 3 gives us more than one failure
# mode to actually design a reject path against.

client = OpenAI(api_key=OPENAI_API_KEY)


# --- Step 1: Fetch --------------------------------------------------------
def fetch_weather(city: str) -> dict:
    """Pull current weather for one city from OpenWeather's free tier."""
    url = "https://api.openweathermap.org/data/2.5/weather"
    params = {"q": city, "appid": OPENWEATHER_API_KEY, "units": "metric"}
    resp = requests.get(url, params=params, timeout=10)
    resp.raise_for_status()
    return resp.json()


# --- Step 2: Land the raw response, untouched -----------------------------
def write_raw_landing(conn, raw_payload: dict) -> int:
    """
    Nothing downstream ever looks at data that didn't pass through here
    first -- even data we eventually reject. This is the audit trail's
    starting point.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw_landing (source, payload, fetched_at)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            ("openweather", json.dumps(raw_payload), datetime.now(timezone.utc)),
        )
        return cur.fetchone()[0]


# --- Step 3: The actual judgment call --------------------------------------
CLASSIFY_PROMPT = """You are a data-quality judge for a weather ingestion pipeline.
Given one OpenWeather reading, decide whether to promote it or flag it for
human review. Extreme-but-real weather is NOT a reason to flag it -- judge
plausibility for the reported location, not for "normal" weather. Flag for
review only when you're genuinely unsure the reading itself is legitimate
(impossible values, nulls where a number is expected, corrupted fields).

Respond with JSON only:
{{"decision": "promote" or "review", "confidence": <float 0-1>, "reasoning": "<one sentence>"}}

Reading:
{reading}
"""


def classify_reading(raw_payload: dict) -> dict:
    """Ask the model to judge the reading; return everything decision_ledger needs."""
    summary = {
        "city": raw_payload.get("name"),
        "temp_c": raw_payload.get("main", {}).get("temp"),
        "humidity": raw_payload.get("main", {}).get("humidity"),
        "weather": raw_payload.get("weather", [{}])[0].get("description"),
    }

    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[{"role": "user", "content": CLASSIFY_PROMPT.format(reading=json.dumps(summary))}],
        temperature=0,
        response_format={"type": "json_object"},  # forces valid JSON back, not "usually valid"
    )

    result = json.loads(response.choices[0].message.content)
    usage = response.usage
    rates = MODEL_PRICING[MODEL_NAME]
    cost_usd = (usage.prompt_tokens * rates["input"] + usage.completion_tokens * rates["output"]) / 1_000_000

    return {
        "decision": result["decision"],
        "confidence": float(result["confidence"]),
        "reasoning": result["reasoning"],
        "model": MODEL_NAME,
        "tokens_used": usage.total_tokens,
        "cost_usd": cost_usd,
        "summary": summary,                    # dict form -- curated.data (JSONB) needs this shape
        "input_summary": json.dumps(summary),  # string form -- decision_ledger needs this shape
    }


# --- Step 4: Every decision gets logged, no exceptions ---------------------
def write_decision_ledger(conn, decision: dict) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO decision_ledger
                (agent, input_summary, decision, confidence, reasoning,
                 model, tokens_used, cost_usd, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                "openweather_agent",
                decision["input_summary"],
                decision["decision"],
                decision["confidence"],
                decision["reasoning"],
                decision["model"],
                decision["tokens_used"],
                decision["cost_usd"],
                datetime.now(timezone.utc),
            ),
        )
        return cur.fetchone()[0]


# --- Step 5: Route on confidence, not on decision alone ---------------------
def write_to_curated(conn, raw_landing_id: int, decision_id: int, decision: dict) -> None:
    """
    'promote' records only. Matches 002_curated.sql exactly: no `status`
    column here at all -- source/record_type/data are the real, required
    columns.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO curated (raw_landing_id, decision_id, source, record_type, data)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (raw_landing_id, decision_id, "openweather", "weather_reading", Json(decision["summary"])),
        )


def write_to_review_queue(conn, raw_landing_id: int, decision_id: int) -> None:
    """
    'review' records. status is always 'pending' at insert time -- it's
    the *review workflow* state (pending -> approved/denied via the CLI
    tool, D5), separate from the agent's promote/review call, which
    already lives in decision_ledger, one join away.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO review_queue (raw_landing_id, decision_id, status)
            VALUES (%s, %s, 'pending')
            """,
            (raw_landing_id, decision_id),
        )


def route_record(conn, raw_landing_id: int, decision_id: int, decision: dict) -> str:
    """
    decision_ledger.decision is what routes the record -- 'promote' here,
    'review' there. Confidence rides along in the ledger for later, it
    doesn't override the model's own call.
    """
    if decision["decision"] == "promote":
        write_to_curated(conn, raw_landing_id, decision_id, decision)
        return "curated"
    write_to_review_queue(conn, raw_landing_id, decision_id)
    return "review_queue"


# --- Entry point -- what the Airflow task actually calls --------------------
def run() -> dict:
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        raw = fetch_weather(CITY)
        raw_landing_id = write_raw_landing(conn, raw)

        decision = classify_reading(raw)
        decision_id = write_decision_ledger(conn, decision)

        target = route_record(conn, raw_landing_id, decision_id, decision)

        conn.commit()
        return {
            "city": CITY,
            "raw_landing_id": raw_landing_id,
            "decision_id": decision_id,
            "routed_to": target,
            "confidence": decision["confidence"],
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    print(run())
