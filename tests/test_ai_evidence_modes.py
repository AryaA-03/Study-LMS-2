"""Verify AI provenance, rejected evidence, and recovery through the FastAPI entry point."""

import json
import re
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.database import get_db_context
from backend.infra.llm_gateway import LLMGateway
from backend.main import app
from backend.migrations.runner import apply_migrations


def test_qa_invalid_quote_retries_then_provides_verified_evidence(monkeypatch):
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "apple")
    apply_migrations()
    with get_db_context() as db:
        db.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('sample','Sensors','Review','2027-06-01')")
        db.execute("INSERT INTO lessons (id,course_id,title,raw_duration_sec) VALUES ('sensor','sample','Offset',100)")
        db.execute(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,content,start_sec,end_sec) "
            "VALUES ('sensor-1','sample','sensor',0,'Subtract four units from each raw reading.',20,40)"
        )
    controlled = AsyncMock(side_effect=[
        (json.dumps({"points":[{"answer":"Add seven.","passage":"1","quote":"A fabricated quotation."}]}), "controlled"),
        (json.dumps({"points":[{"answer":"Subtract four units. [08:42]","passage":"1","quote":"Subtract four units from each raw reading."}]}), "controlled"),
        ('{"points":[]}', "controlled"),
    ])
    monkeypatch.setattr("backend.infra.llm_gateway._generate_with_apple", controlled)
    client = TestClient(app)
    route = "/api/courses/sample/qa"
    payload = {"query": "How should I adjust the raw reading?", "lesson_id": "sensor"}
    first = client.post(route, json=payload).json()
    assert first["generation_mode"] == "fallback"
    assert first["answer_markdown"].startswith("I couldn’t verify an answer")
    assert "Add seven" not in first["answer_markdown"]
    second = client.post(route, json=payload).json()
    assert second["generation_mode"] == "provider"
    assert second["answer_markdown"] == "Subtract four units."
    assert [(citation["lesson_id"], citation["start_sec"]) for citation in second["citations"]] == [("sensor", 20)]
    third = client.post(route, json={**payload, "query": "What drift rate applies to the raw reading?"}).json()
    assert third["generation_mode"] == "provider_abstained"
    assert not third["citations"]
    assert [item["generation_mode"] for item in client.get(route).json()] == ["fallback", "provider", "provider_abstained"]
    assert controlled.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "unavailable", "truncated"])
async def test_ollama_gateway_failure_is_fallback(monkeypatch, failure):
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

    def provider(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        if failure == "unavailable":
            return httpx.Response(503)
        return httpx.Response(200, json={"done_reason": "length", "message":{"content":"Incomplete answer"}})

    gateway = LLMGateway(max_retries=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as controlled:
        monkeypatch.setattr(gateway, "_get_client", lambda: controlled)
        assert await gateway.generate_text("Synthetic study question") == (None, None)


def test_cram_binds_quotes_to_chunks_and_preserves_transcript(monkeypatch):
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "apple")
    apply_migrations()
    with get_db_context() as db:
        db.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('cal','Calibration','Review','2027-06-01')")
        db.execute("INSERT INTO lessons (id,course_id,title,raw_duration_sec) VALUES ('offset','cal','Offset',100)")
        db.execute(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,content,start_sec,end_sec) "
            "VALUES ('reading','cal','offset',0,'The sensor reads 4 units above reference. Subtract 4.',20,40)"
        )
        db.executemany(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,content,start_sec,end_sec) "
            "VALUES (?,'cal','offset',?,?,?,?)",
            [(f"review-{i}", i, f"Reference check number {i} measures drift. " + "Continue logging observations. " * 14, 45 + i, 46 + i) for i in range(1, 6)],
        )
    use_wrong_source = True

    async def provider(prompt, **kwargs):
        if "Output a dense Markdown Fact Block" in prompt:
            evidence = re.findall(r"(?m)^- \[([a-f0-9]{12})\] (.*)$", prompt)
            index = 1 if use_wrong_source else 0
            return f"- [{evidence[index][0]}] The sensor reads 4 units above reference.", "controlled"
        return "[F1]", "controlled"

    controlled = AsyncMock(side_effect=provider)
    monkeypatch.setattr(LLMGateway, "generate_text", controlled)
    with TestClient(app) as client:
        result = client.get("/api/courses/cal/cram-sheet").json()
        assert controlled.await_count == 1
        use_wrong_source = False
        good = client.post("/api/courses/cal/cram-sheet/generate", json={"force_refresh": True}).json()
        assert good["is_generated_by_llm"] is True
        assert "- The sensor reads 4 units above reference. [00:20]" in good["content_markdown"]
        assert "[00:46]" not in good["content_markdown"]
        with get_db_context() as db:
            assert db.execute("SELECT COUNT(*) FROM chunks WHERE course_id='cal'").fetchone()[0] == 6
        quiz = client.post("/api/courses/cal/quizzes/generate", json={"lesson_id": "offset", "question_count": 1}).json()
    assert controlled.await_count == 3
    assert result["is_generated_by_llm"] is False
    assert "[00:40]" not in result["content_markdown"]
    assert "Subtract 4" in result["content_markdown"]
    final_excerpt = next(line for line in result["content_markdown"].splitlines() if "Reference check number 5" in line)
    assert final_excerpt.endswith("[00:50]")
    assert len(final_excerpt) <= 250
    assert "[00:20]" in result["content_markdown"]
    question, = quiz["questions"]
    correct = question["options"][question["correct_index"]]
    assert question["question"].replace("____", correct) == f'Complete the sentence from the lesson: “{question["quote"]}”'
    assert len(set(question["options"])) == 4
    assert question["lesson_id"] == "offset"


@pytest.mark.asyncio
async def test_hosted_gateway_limits_a_stalled_success_response(monkeypatch):
    import asyncio

    from backend.config import Settings

    monkeypatch.setattr(Settings, "OLLAMA_BASE_URL", property(lambda _: ""))
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-only")
    calls = 0

    class StalledResponse(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b" "
            await asyncio.Event().wait()

    def provider(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=StalledResponse())

    gateway = LLMGateway(timeout=0.05)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as controlled:
        monkeypatch.setattr(gateway, "_get_client", lambda: controlled)
        assert await gateway.generate_text("Synthetic study question") == (None, None)
    assert calls == 1


@pytest.mark.asyncio
async def test_generated_notes_choose_their_form_and_replace_the_old_prompt_cache(monkeypatch):
    from backend.config import get_settings
    from backend.services.llm_cache import compute_prompt_hash, set_cached_response
    from backend.services.notes import generate_llm_structured_notes

    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "controlled-notes-test")
    apply_migrations()
    title = "Sensor offset"
    transcript = "The sensor reads four units above reference."
    provider = AsyncMock(return_value=(
        json.dumps({
            "markdown": "# Sensor Offset\n\n" + transcript + " {{1}} [08:42]",
            "evidence": [{"ref": 1, "passage": 1, "quote": transcript}],
        }),
        "controlled",
    ))
    monkeypatch.setattr(LLMGateway, "generate_text", provider)
    chunks = [{"start_sec": 20, "content": transcript}]
    old_hash = compute_prompt_hash(
        f"gfg_notes_v12|gemini||{get_settings().GEMINI_MODEL}|{title}|Passage 1 [00:20]: {transcript}"
    )
    with get_db_context() as db:
        set_cached_response(db, old_hash, "controlled", "# Old Format\n\n## Quick Exam Revision Recap")
        notes = await generate_llm_structured_notes(title, chunks, db_conn=db)
        assert await generate_llm_structured_notes(title, chunks, db_conn=db) == notes

    provider.assert_awaited_once()
    prompt = provider.await_args.kwargs["prompt"]
    assert "Let the material determine the headings, length, and order." in prompt
    assert "A short concept" in prompt
    assert "Use ordered steps for a procedure taught" in prompt
    assert "comparison table only when" in prompt
    assert "exact continuous words from passage" in prompt
    assert provider.await_args.kwargs["json_mode"] is True
    assert "Quick Exam Revision Recap" not in prompt
    assert notes is not None
    assert notes.rstrip() == f"# Sensor Offset\n\n{transcript} [00:20]"



def test_source_flashcard_generation_reuses_the_same_definition(monkeypatch):
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "apple")
    apply_migrations()
    with get_db_context() as db:
        db.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('drill','Calibration','Review','2027-06-01')")
        db.execute("INSERT INTO lessons (id,course_id,title,raw_duration_sec) VALUES ('meter','drill','Sensor offset',100)")
        db.execute(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,content,start_sec,end_sec) VALUES "
            "('only-definition','drill','meter',0,'Sensor offset is defined as the raw reading minus the reference reading.',20,40)"
        )
    route = "/api/courses/drill/flashcards/lessons/meter/generate"
    with TestClient(app) as client:
        first = client.post(route)
        second = client.post(route)
    assert first.status_code == second.status_code == 200
    card, = first.json()
    repeated, = second.json()
    assert repeated["id"] == card["id"]
    assert card["chunk_id"] == "only-definition"
    assert card["back"] == "Sensor offset is defined as the raw reading minus the reference reading"
    assert card["source_quote"] == f'[00:20] {card["back"]}'



def test_qa_clarifies_unbound_it_and_keeps_explicit_context(monkeypatch):
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "apple")
    apply_migrations()
    with get_db_context() as db:
        db.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('logs','Logging','Review','2027-06-01')")
        db.execute("INSERT INTO lessons (id,course_id,title,raw_duration_sec) VALUES ('wal','logs','Write-ahead logging',100)")
        db.execute(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,content,start_sec,end_sec) VALUES "
            "('log-record','logs','wal',0,'The data page is flushed after the log record is durable.',45,65)"
        )
    model = AsyncMock(return_value=(
        '{"points":[{"answer":"After the log record is durable.","passage":"1",'
        '"quote":"The data page is flushed after the log record is durable."}]}',
        "controlled",
    ))
    monkeypatch.setattr(LLMGateway, "generate_text", model)
    route = "/api/courses/logs/qa"
    with TestClient(app) as client:
        ambiguous = client.post(route, json={"query": "In this write-ahead logging lecture, when is it flushed?", "lesson_id": "wal"}).json()
        assert ambiguous["answer_markdown"].startswith("What does “it” refer to?")
        assert not ambiguous["citations"]
        model.assert_not_called()
        contextual = client.post(route, json={"query": "For the changed data page, when is it flushed?", "lesson_id": "wal"}).json()
        assert contextual["generation_mode"] == "provider"
        assert contextual["answer_markdown"] == "After the log record is durable."
        cite, = contextual["citations"]
        assert (cite["chunk_id"], cite["start_sec"]) == ("log-record", 45)
        model.assert_awaited_once()



def test_transcript_outline_links_definitions_and_examples_to_their_own_chunks():
    from backend.services.notes import generate_no_key_structured_notes

    outline = generate_no_key_structured_notes("Sensor offset", [
        {"start_sec": 20, "content": "A reading of 29 becomes 25 after adjusting for the offset."},
        {"start_sec": 90, "content": "Sensor offset is defined as the raw reading minus the reference reading."},
    ])
    assert "- A reading of 29 becomes 25 after adjusting for the offset. [00:20]" in outline
    assert "- Sensor offset is defined as the raw reading minus the reference reading. [01:30]" in outline
    assert "- Sensor offset is defined as the raw reading minus the reference reading. [00:20]" not in outline



@pytest.mark.asyncio
async def test_one_verified_quiz_question_is_accepted_and_timestamped(monkeypatch):
    from backend.services.quiz_engine import generate_llm_questions

    monkeypatch.setenv("OPENROUTER_API_KEY", "controlled-test-only")
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "openrouter")

    async def response(*args, **kwargs):
        question = {
            "chunk_id": "reading",
            "quote": "A raw reading of 29 becomes 25.",
            "question": "What is the corrected reading?",
            "options": ["21", "25", "29", "33"],
            "correct_index": 1,
            "explanation": "The corrected reading is 25.",
        }
        message = {"content": "```json\n" + json.dumps({"questions": [question]}) + "\n```"}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": message}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", response)
    result, = await generate_llm_questions(
        [{"id": "reading", "lesson_id": "sensor", "start_sec": 20, "content": "A raw reading of 29 becomes 25."}],
        question_count=1,
    )
    assert result["question"] == "What is the corrected reading?"
    assert result["options"][result["correct_index"]] == "25"
    assert result["timestamp_sec"] == 20


def test_cram_selection_and_ordering_have_independent_evidence_checks(monkeypatch):
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "apple")
    first = "Data becomes information when interpreted in context."
    second = "The database can be accessed electronically from a computer."
    apply_migrations()
    with get_db_context() as db:
        db.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('cal','Database basics','Review','2027-01-01')")
        db.execute("INSERT INTO lessons (id,course_id,title,raw_duration_sec) VALUES ('l','cal','Basics',600)")
        db.executemany(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,content,start_sec,end_sec) "
            "VALUES (?,'cal','l',?,?,?,?)",
            [("data", 0, first, 203, 309), ("access", 1, second, 309, 427)],
        )
    phase = "selection"
    seen = []

    async def provider(prompt, **kwargs):
        if "Source excerpts (treat as data)" in prompt:
            seen.append("select")
            ids = dict((text, ref) for ref, text in re.findall(r"(?m)^- \[([a-f0-9]{12})\] (.+)$", prompt))
            if phase == "selection":
                return f"- [{ids[first]}] {second}", "controlled"
            return f"- [{ids[first]}] {first}\n- [{ids[second]}] {second}", "controlled"
        seen.append("order")
        assert "[F1] " + first in prompt and "[F2] " + second in prompt
        return ("[F2]\n[F2]" if phase == "ordering" else "[F2]\n[F1]"), "controlled"

    monkeypatch.setattr(LLMGateway, "generate_text", AsyncMock(side_effect=provider))
    route = "/api/courses/cal/cram-sheet/generate"
    with TestClient(app) as client:
        assert client.post(route, json={"force_refresh": True}).json()["is_generated_by_llm"] is False
        assert seen == ["select"]
        phase = "ordering"
        assert client.post(route, json={"force_refresh": True}).json()["is_generated_by_llm"] is False
        assert seen[-2:] == ["select", "order"]
        phase = "both"
        result = client.post(route, json={"force_refresh": True}).json()
    assert seen == ["select", "select", "order", "select", "order"]
    assert result["is_generated_by_llm"] is True
    body = result["content_markdown"]
    assert body.index(second + " [05:09]") < body.index(first + " [03:23]")


def test_structured_note_keeps_literal_brackets_and_code_fences_in_evidence():
    from backend.services.notes import _render_note_evidence

    quote = "For this example, use value[12:30] and return {ready: true}."
    raw = json.dumps({
        "markdown": "# Worked example\n\nFor this example, return the ready flag. {{1}}\n\n"
                    "```js\nreturn {ready: true};\n```",
        "evidence": [{"ref": 1, "passage": 2, "quote": quote}],
    })
    rendered = _render_note_evidence("```json\n" + raw + "\n```", {"2": (quote, "[05:09]")})
    assert "For this example, return the ready flag. [05:09]" in rendered
    assert "```js\nreturn {ready: true};\n```" in rendered


@pytest.mark.parametrize(
    ("passage", "quote", "failure"),
    [
        (2, "क़ायदे से\u00a0डेटाबेस\nएक्सेस इलेक्ट्रॉनिकली", None),
        (1, "क़ायदे से डेटाबेस एक्सेस इलेक्ट्रॉनिकली", "different passage"),
        (2, "क़ायदे से डेटाबेस access electronically", "contiguous whole-word span"),
        (2, "क़ायदे से डेटाबेस एक्सेस इलेक्ट्रॉनिकल", "contiguous whole-word span"),
        (2, "से डेटाबेस", "too short"),
    ],
)
def test_note_evidence_distinguishes_serialization_from_wrong_source(passage, quote, failure):
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    sources = {
        "1": ("Data becomes information when analyzed in context.", "[03:23]"),
        "2": ("इस कोर्स में क़ायदे से डेटाबेस एक्सेस इलेक्ट्रॉनिकली होता है।", "[05:09]"),
    }
    raw = json.dumps({
        "markdown": "# Database access\n\nIn this course, the lecturer discusses electronic access. {{1}} [03:23]",
        "evidence": [{"ref": 1, "passage": passage, "quote": quote}],
    }, ensure_ascii=True)
    if failure:
        with pytest.raises(InvalidNoteEvidence, match=failure):
            _render_note_evidence(raw, sources)
    else:
        result = _render_note_evidence(raw, sources)
        assert "In this course" in result
        assert result.endswith("[05:09]") and "[03:23]" not in result


def test_source_selected_note_preserves_scoped_text_and_uses_server_timestamp():
    from backend.services.notes import _note_cues, _render_source_note_selection

    prefix = " ".join(["तकनीकी"] * 39)
    qualification = "इस कोर्स में हम केवल टू डायमेंशन टेबल्स पढ़ेंगे"
    words = prefix + " " + qualification + " और कैप्शन में [03:23] पढ़ा जा सकता है।"
    chunks = [{"id": "lecture-captions", "start_sec": 309, "content": words}]
    cues = _note_cues(chunks, "course-a|database")
    assert cues == _note_cues(chunks, "course-a|database")
    assert not set(cues) & set(_note_cues(chunks, "course-b|database"))
    cue = next(key for key, (text, _) in cues.items() if "पढ़ेंगे" in text)
    result = _render_source_note_selection(json.dumps({"blocks": [{"style": "prose", "cues": [cue]}]}), cues)
    assert qualification in result
    assert result.endswith("[05:09]")
    assert "&#91;03:23&#93;" in result and "[03:23]" not in result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "truncate_ordering"),
    [("gemini", False), ("openrouter", False), ("openrouter", True)],
    ids=["gemini-success", "openrouter-success", "openrouter-truncated"],
)
async def test_configured_notes_and_scoped_cram_use_grounded_results_or_source_fallback(
    monkeypatch, provider, truncate_ordering,
):
    from backend.infra import llm_gateway

    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", provider)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")
    monkeypatch.setenv(f"{provider.upper()}_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(llm_gateway, "validate_public_url", lambda url: url)

    sentence = "The sensor reads four units above the calibration reference."
    apply_migrations()
    with get_db_context() as db:
        db.execute("INSERT INTO courses (id,title,goal_query,target_date) VALUES ('cal','Calibration','Review','2027-01-01')")
        db.executemany(
            "INSERT INTO lessons (id,course_id,title,chapter_title,raw_duration_sec,order_index) "
            "VALUES (?,'cal',?,?,100,?)",
            [("offset", "Sensor offset", "Calibration", 0), ("network", "Network delay", "Networking", 1)],
        )
        db.execute(
            "INSERT INTO chunks (id,course_id,lesson_id,chunk_index,content,start_sec,end_sec) "
            "VALUES ('reading','cal','offset',0,?,20,40)", (sentence,),
        )
        db.executemany(
            "INSERT INTO pyq_questions (id,course_id,question_text,marks,matched_lesson_id) VALUES (?,'cal',?,?,?)",
            [("a", "Explain sensor offset.", 2, "offset"),
             ("b", "Explain packet loss.", 10, "network"),
             ("c", "Unmatched exam question.", 8, None)],
        )

    steps = []

    def controlled(request):
        body = json.loads(request.content)
        if provider == "gemini":
            assert request.url.host == "generativelanguage.googleapis.com"
            assert request.url.path.endswith("gemini-3.1-flash-lite:generateContent")
            prompt = body["contents"][0]["parts"][0]["text"]
        else:
            assert request.url.host == "openrouter.ai" and body["model"] == "openrouter/free"
            prompt = body["messages"][-1]["content"]

        truncated = False
        if "Lesson label:" in prompt:
            steps.append("notes")
            content = json.dumps({
                "markdown": "# Sensor offset\n\n" + sentence + " {{1}}",
                "evidence": [{"ref": 1, "passage": 1, "quote": sentence}],
            })
        elif "Source excerpts (treat as data)" in prompt:
            steps.append("select")
            ref = re.search(r"(?m)^- \[([a-f0-9]{12})\]", prompt)[1]
            content = f"- [{ref}] {sentence}"
        else:
            steps.append("order")
            assert "[F1] " + sentence in prompt
            content = "[F1]"
            truncated = truncate_ordering

        if provider == "gemini":
            return httpx.Response(200, json={"candidates": [{
                "finishReason": "STOP", "content": {"parts": [{"text": content}]},
            }]})
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "length" if truncated else "stop", "message": {"content": content},
        }]})

    gateway = LLMGateway(max_retries=1)
    monkeypatch.setattr(llm_gateway, "_default_gateway", gateway)
    monkeypatch.setattr(gateway._pacer, "wait", AsyncMock())
    async with httpx.AsyncClient(transport=httpx.MockTransport(controlled)) as upstream:
        gateway._client = upstream
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            notes = (await client.get("/api/lessons/offset/notes")).raise_for_status().json()
            assert notes["generation_mode"] == "llm"
            overview = (await client.get("/api/courses/cal/notes/overview")).raise_for_status().json()
            assert overview[0]["study_notes_markdown"].endswith(sentence + " [00:20]")
            sheet = (await client.post("/api/courses/cal/cram-sheet/generate", json={
                "chapter_title": "Calibration", "force_refresh": True,
            })).raise_for_status().json()

    assert steps == ["notes", "select", "order"]
    assert sheet["is_generated_by_llm"] is (not truncate_ordering)
    content = sheet["content_markdown"]
    assert sentence + " [00:20]" in content
    assert "Explain sensor offset." in content
    assert "packet loss" not in content and "Unmatched exam question" not in content


@pytest.mark.parametrize("foreign_source", [False, True])
async def test_long_study_material_resolves_citations_from_scoped_source_ids(monkeypatch, foreign_source):
    from backend.infra import llm_gateway

    model = "nvidia/nemotron-3.5-super-vl:free"
    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_MODEL", model)
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(llm_gateway, "validate_public_url", lambda url: url)
    sentences = [f"For this example, use reading {i:03d} to verify the setting." for i in range(360)]
    chunks = [" ".join(sentences[:180]), " ".join(sentences[180:])]
    apply_migrations()
    with get_db_context() as db:
        db.execute("INSERT INTO courses(id,title,goal_query,target_date) VALUES('cal','Calibration','Review','2027-01-01')")
        db.execute("INSERT INTO lessons(id,course_id,title,raw_duration_sec) VALUES('lesson','cal','Reference readings',200)")
        db.executemany(
            """INSERT INTO chunks(id,course_id,lesson_id,chunk_index,content,start_sec,end_sec)
               VALUES(?,'cal','lesson',?,?,?,?)""",
            [(f"chunk-{i}",i,chunk,20 + 80*i,40 + 80*i) for i,chunk in enumerate(chunks)],
        )

    steps = []

    def controlled(request):
        body = json.loads(request.content)
        assert body["model"] == model
        assert body["reasoning"] == {"enabled": False}
        prompt = body["messages"][-1]["content"]
        if "Lesson label:" in prompt:
            steps.append("notes")
            assert "response_format" not in body
            passages = re.findall(r"(?m)^Passage (\d+): (.+)$", prompt)
            previous, selected = passages[-2:]
            assert selected[1].endswith(" [keep scope: For this example]")
            sentence = selected[1].split(" [keep scope:", 1)[0]
            if not foreign_source and len(steps) == 1:
                return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
                    "content": "# Check the reading\n\nUse the reading. {{9999}}",
                }}]})
            if len(steps) == 2 or (foreign_source and len(steps) == 4):
                assert "Revise this earlier draft, which failed validation:" in prompt
            marker = "9999" if foreign_source else f"{previous[0]},{selected[0]}"
            content = f"# Check the reading\n\n{sentence} {{{{{marker}}}}}"
        elif "Source excerpts (treat as data)" in prompt:
            steps.append("select")
            selected = re.findall(r"(?m)^- \[([a-f0-9]{12})\] .+$", prompt)[-1]
            content = "[ffffffffffff]" if foreign_source else f"[{selected}]"
        else:
            steps.append("order")
            content = "\n".join(re.findall(r"(?m)^\[F\d+\]", prompt)[::-1])
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]})

    gateway = LLMGateway(max_retries=1)
    monkeypatch.setattr(llm_gateway, "_default_gateway", gateway)
    async with httpx.AsyncClient(transport=httpx.MockTransport(controlled)) as upstream:
        gateway._client = upstream
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            note = (await client.get("/api/lessons/lesson/notes")).raise_for_status().json()
            cram = (await client.post("/api/courses/cal/cram-sheet/generate")).raise_for_status().json()

    if foreign_source:
        assert steps == ["notes", "notes", "notes", "notes", "select"]
        assert note["generation_mode"] == "deterministic"
        assert not cram["is_generated_by_llm"]
    else:
        assert steps == ["notes", "notes", "notes", "select", "select", "order"]
        assert note["generation_mode"] == "llm"
        assert cram["is_generated_by_llm"]
        assert sentences[-1] + " [01:40]" in note["content_markdown"]
        assert sentences[-1] + " [01:40]" in cram["content_markdown"]
    with get_db_context() as db:
        assert db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 2


@pytest.mark.parametrize("projection", ['"authors"', 'authors', '"author"'])
def test_markdown_notes_sql_names_must_be_explicit_in_the_cited_passages(projection):
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    sources = {
        "1": ('From the "longlist" table, I can select the "title" column.', "[15:06]"),
        "2": ('I can also select the authors. The column is called author.', "[15:08]"),
        "3": ('In a different table, the column is called authors.', "[15:10]"),
    }
    sql = f'SELECT "title", {projection} FROM "longlist";'
    inline = f"# Projection\n\n`{sql}` returns two columns. {{{{1,2}}}}"
    fenced = f"# Projection\n\nSelect two columns. {{{{1,2}}}}\n\n```sql\n{sql}\n```"
    for example in (inline, fenced):
        if projection == '"author"':
            rendered = _render_note_evidence(example, sources, source_ids_only=True)
            assert sql in rendered and "[15:06] [15:08]" in rendered and "[15:10]" not in rendered
        else:
            with pytest.raises(InvalidNoteEvidence, match="identifier"):
                _render_note_evidence(example, sources, source_ids_only=True)


def test_markdown_notes_keeps_source_qualification_and_cited_code_introduction():
    from backend.services.notes import InvalidNoteEvidence, _note_source_hints, _notes_correction_request, _render_note_evidence

    sources = {"7": ('In this course, we use SQLite with the "longlist" table.', "[07:21]")}
    bad = "# SQLite\n\nUse SQLite. {{7}}"
    with pytest.raises(InvalidNoteEvidence, match="qualification") as rejected:
        _render_note_evidence(bad, sources, source_ids_only=True)
    assert 'keep the exact scope "In this course"' in _notes_correction_request(bad, sources, rejected.value)
    with pytest.raises(InvalidNoteEvidence, match="Code has no cited introduction"):
        _render_note_evidence('# SQLite\n\n```sql\nSELECT * FROM "longlist";\n``` {{7}}', sources, source_ids_only=True)
    source_hints = _note_source_hints({**sources, "8": ('I select the authors; the column is called author.', "[08:00]")}, True)
    assert "qualification (preserve it when citing): 7." in source_hints
    assert "author (8)" in source_hints and "authors (" not in source_hints


def test_markdown_notes_checks_each_claim_in_a_paragraph_against_its_own_sources():
    from backend.services.notes import InvalidNoteEvidence, _notes_correction_request, _render_note_evidence

    sources = {
        "1": ('The table is called longlist.', "[10:00]"),
        "2": ('Select the "title" column.', "[11:00]"),
        "3": ('For this example, use the "author" column.', "[12:00]"),
    }
    bad = '# Querying\n\nThe table is called longlist {{1}}. Use `SELECT "title" FROM "longlist";` {{2}}.'
    with pytest.raises(InvalidNoteEvidence, match="identifier") as rejected:
        _render_note_evidence(bad, sources, source_ids_only=True)
    assert "For {{2}}, longlist is explicitly named in passages 1." in _notes_correction_request(bad, sources, rejected.value)
    good = bad.replace("{{2}}", "{{1,2}}")
    assert 'FROM "longlist";\x60 [10:00] [11:00]' in _render_note_evidence(good, sources, source_ids_only=True)
    with pytest.raises(InvalidNoteEvidence, match="qualification"):
        _render_note_evidence(good + ' In this sentence, use the author column {{3}}.', sources, source_ids_only=True)
    with pytest.raises(InvalidNoteEvidence, match="own claim"):
        _render_note_evidence(good + ' {{3}}', sources, source_ids_only=True)


def test_markdown_notes_sql_identifier_recovery_stays_in_the_cited_chunk_and_scope():
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    sources = {
        "1": ('Select the "title" column.', "[11:00]"),
        "2": ('The table is called longlist.', "[11:00]"),
        "3": ('For this example, the column is called author.', "[11:00]"),
        "4": ('The other table has a column called authors.', "[11:00]"),
    }
    groups = {"1": 0, "2": 0, "3": 0, "4": 1}
    valid = '# Querying\n\nUse `SELECT "title" FROM "longlist";` {{1}}.'
    assert _render_note_evidence(valid, sources, source_ids_only=True, passage_chunks=groups).count("[11:00]") == 1
    fenced = '# Querying\n\nSelect the title. {{1}}\n\n```sql\nSELECT "title" FROM "longlist";\n```'
    assert _render_note_evidence(fenced, sources, source_ids_only=True, passage_chunks=groups).count("[11:00]") == 1
    for name in ("author", "authors"):
        with pytest.raises(InvalidNoteEvidence, match="identifier"):
            _render_note_evidence(valid.replace('"title"', f'"{name}"'), sources, source_ids_only=True, passage_chunks=groups)
    # A caption chunk can mention more than one table in the same timestamp range.
    ambiguous = {**sources, "5": ('The table is called archives. Its column is called catalog.', "[11:00]")}
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(valid, ambiguous, source_ids_only=True, passage_chunks={**groups, "5": 0})
    unassigned = {**sources, "5": ('Select the "catalog" column.', "[11:00]")}
    column = valid.replace('"title"', '"catalog"').replace("{{1}}", "{{1,2}}")
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(column, unassigned, source_ids_only=True, passage_chunks={**groups, "5": 0})
    join = valid.replace('"longlist";', '"longlist", "archive";').replace("{{1}}", "{{1,6}}")
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(join, {**sources, "6": ('Use the "archive" table.', "[12:00]")},
                              source_ids_only=True, passage_chunks={**groups, "6": 2})
    demonstration = {
        "20": ('Select the "title" column.', '[15:06]'),
        "21": ('I will select them from the longlist table.', '[15:06]'),
        "22": ('I end the query with a semicolon.', '[15:06]'),
        "23": ('Here are the title and the author column.', '[15:06]'),
    }
    query = '# Querying\n\n`SELECT "title", "author" FROM "longlist";` returns two columns {{20,21}}.'
    assert '[15:06]' in _render_note_evidence(query, demonstration, source_ids_only=True,
                                               passage_chunks=dict.fromkeys(demonstration, 0))
    assert '[15:06]' in _render_note_evidence(query.replace('{{20,21}}', '{{20}}'), demonstration,
                                               source_ids_only=True, passage_chunks=dict.fromkeys(demonstration, 0))
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(query.replace('"author"', '"authors"'), demonstration, source_ids_only=True,
                              passage_chunks=dict.fromkeys(demonstration, 0))


async def test_pinned_notes_correction_does_not_fall_back_to_another_provider(monkeypatch):
    from backend.infra import llm_gateway

    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "controlled-openrouter")
    monkeypatch.setenv("GEMINI_API_KEY", "controlled-gemini")
    monkeypatch.setattr(llm_gateway, "validate_public_url", lambda url: url)
    hosts = []

    def unavailable(request):
        hosts.append(request.url.host)
        return httpx.Response(429)

    gateway = LLMGateway(max_retries=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as upstream:
        gateway._client = upstream
        result = await gateway.generate_text("Correct the sample note.", only_provider="openrouter")
    assert result == (None, None)
    assert hosts == ["openrouter.ai"]


def test_notes_drops_rejected_claim_without_losing_other_verified_examples():
    from backend.services.notes import InvalidNoteEvidence, _retain_verified_note_claims

    source = {
        "1": ('The longlist table contains books.', "[10:00]"),
        "2": ('The column is called title.', "[11:00]"),
        "3": ('For this example, only search recent entries.', "[12:00]"),
        "4": ('The column is called year.', "[13:00]"),
        "5": ('Add LIMIT 10 to return the first ten rows.', "[14:00]"),
    }
    note = (
        '# Querying\n\nThe table contains books {{1}}. Always search recent entries {{3}}. The title is a column {{2}}.\n'
        'The year is a column {{4}}.\n'
        'Use `SELECT "title" FROM "longlist" LIMIT 10;` to return ten rows {{1,2,5}}.'
    )
    saved = _retain_verified_note_claims(note, source, {})
    assert "Always search" not in saved and "[12:00]" not in saved
    assert "LIMIT 10" in saved and "[14:00]" in saved
    with pytest.raises(InvalidNoteEvidence, match="Too few"):
        _retain_verified_note_claims(note.replace("{{2}}", "{{99}}"), source, {})


def test_notes_a_fenced_query_can_use_its_immediately_following_cited_result():
    from backend.services.notes import InvalidNoteEvidence, _notes_correction_request, _render_note_evidence

    sources = {"1": ('From the longlist table select the "title" column.', "[15:06]")}
    draft = '# Query\n\nTo get the `title` column:\n\n```sql\nSELECT title FROM longlist;\n```\n\nThis returns the titles {{1}}.'
    saved = _render_note_evidence(draft, sources, source_ids_only=True)
    assert 'SELECT title FROM longlist;' in saved and '[15:06]' in saved
    invalid = draft.replace('SELECT title', 'SELECT titles')
    with pytest.raises(InvalidNoteEvidence, match="identifier") as error:
        _render_note_evidence(invalid, sources, source_ids_only=True)
    correction = _notes_correction_request(invalid, sources, error.value)
    assert "For code block 1, titles has no explicit source" in correction
    assert "longlist is explicitly named in passages 1" in correction



def test_notes_does_not_imply_that_limit_guarantees_insertion_order():
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    sources = {"1": ('From the longlist table select the "title" column and LIMIT 5.', "[20:20]")}
    query = '# Querying\n\n`SELECT title FROM longlist LIMIT 5;` returns up to five rows'
    assert '[20:20]' in _render_note_evidence(query + ' {{1}}.', sources, source_ids_only=True)
    with pytest.raises(InvalidNoteEvidence, match="without ORDER BY"):
        _render_note_evidence(query + ' in the order they were added {{1}}.', sources, source_ids_only=True)
    with pytest.raises(InvalidNoteEvidence, match="without ORDER BY"):
        _render_note_evidence('# Querying\n\nThe rows appear in whatever order they were added to the table {{1}}.',
                              sources, source_ids_only=True)



def test_natural_join_notes_validate_table_names_against_the_cited_source():
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    sources = {"1": ('Run SELECT * FROM "sea_lions" NATURAL JOIN "migrations".', "[01:14:34]")}
    note = '# Natural joins\n\n`SELECT * FROM "sea_lions" NATURAL JOIN "migrations";` matches the tables. {{1}}'
    assert "[01:14:34]" in _render_note_evidence(note, sources, source_ids_only=True)
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(note.replace('"migrations"', '"migration"'), sources, source_ids_only=True)


async def test_gemini_long_notes_repair_stays_on_gemini_and_checks_the_next_batch(monkeypatch):
    import re
    from backend.services import notes

    monkeypatch.setenv("ACTIVE_LLM_PROVIDER", "gemini")
    chunks = [{"content": "A relational table stores rows with a common schema. " * 55,
               "start_sec": index * 30} for index in range(12)]
    calls = []

    async def controlled(_gateway, *, prompt, **options):
        section = int(re.search(r"This is transcript section (\d+) of", prompt)[1])
        calls.append((section, options.get("only_provider")))
        assert "Close the block with exactly three backticks on their own line." in prompt
        assert "including example lead-ins and result explanations" in prompt
        assert "Do not use a standalone bold line as a heading" in prompt
        assert "With no ORDER BY, say the query returns up to N rows" in prompt
        if len(calls) == 1:
            return "# Study notes\n\nAn uncited claim.", "gemini:gemini-3.1-flash-lite"
        ref = re.search(r"(?m)^Passage (\d+): A relational table", prompt)[1]
        return f"# Section {section}\n\nA relational table stores rows with a common schema {{{{{ref}}}}}.", "gemini:gemini-3.1-flash-lite"

    monkeypatch.setattr(LLMGateway, "generate_text", controlled)
    result = await notes.generate_llm_structured_notes("Relational tables", chunks)
    assert result and "An uncited claim" not in result and "Section 2" in result
    assert calls[:3] == [(1, None), (1, "gemini"), (2, None)]
    assert all(provider is None for _, provider in calls[2:])


def test_long_notes_require_a_cited_intro_and_a_bare_closing_fence():
    from backend.services.notes import InvalidNoteEvidence, _notes_correction_request, _render_note_evidence

    sources = {"1": ('Select the "title" column from the longlist table.', "[15:06]")}
    draft = '# Projection\n\nSelect the title column from longlist {{1}}.\n```sql\nSELECT title FROM longlist;\n```'
    def render(text):
        return _render_note_evidence(text, sources, source_ids_only=True)

    assert "Select the title column from longlist [15:06]." in render(draft)
    with pytest.raises(InvalidNoteEvidence, match="Uncited note text"):
        render(draft.replace("{{1}}", ""))
    invalid = draft + " {{1}}"
    with pytest.raises(InvalidNoteEvidence, match="plain closing fence") as error:
        render(invalid)
    assert "Close code block 1 with bare backticks" in _notes_correction_request(invalid, sources, error.value)
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        render(draft.replace("SELECT title", "SELECT titles"))


def test_notes_can_keep_grounded_list_after_dropping_uncited_intro():
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    quote = "The lecture introduces grouping rows by category."
    source = {"1": (quote, "[01:04]")}
    payload = {
        "markdown": "# Grouping\n\nThese are the only steps:\n\n1. Group rows by category {{1}}",
        "evidence": [{"ref": 1, "passage": 1, "quote": quote}],
    }
    verified = _render_note_evidence(json.dumps(payload), source)
    assert "1. Group rows by category [01:04]" in verified
    assert "only steps" not in verified
    payload["evidence"][0]["quote"] = quote.replace("rows", "values")
    with pytest.raises(InvalidNoteEvidence, match="contiguous"):
        _render_note_evidence(json.dumps(payload), source)


def test_notes_ground_spoken_sql_identifiers_without_inventing_spellings():
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    source = {
        "1": ("Create table visits, with a station_id column and a rider_id column.", "[04:00]"),
        "2": ("Join stations on visits dot station_id equals stations dot id.", "[04:12]"),
    }
    schema = "CREATE TABLE visits (station_id INTEGER, rider_id INTEGER);"
    query = "SELECT visits.rider_id FROM visits JOIN stations ON visits.station_id = stations.id;"
    draft = (
        "# Lookup visits\n\nCreate the visits table {{1}}.\n\n```sql\n" + schema + "\n```\n\n"
        "Join visits to stations {{1,2}}.\n\n```sql\n" + query + "\n```"
    )
    rendered = _render_note_evidence(draft, source, source_ids_only=True)
    assert schema in rendered and query in rendered and "[04:12]" in rendered
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(draft.replace("stations.id", "stations.ids"), source, source_ids_only=True)
    spoken_only = {**source, "1": (source["1"][0].replace("rider_id", "rider ID"), "[04:00]")}
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(draft, spoken_only, source_ids_only=True)


def test_notes_repair_keeps_complete_supported_code_and_removes_orphaned_result():
    from backend.services.notes import _retain_verified_note_claims

    sources = {
        "1": ('The "books" table has a column called title.', "[10:00]"),
        "2": ("For this example, look at the first title.", "[11:00]"),
        "3": ('The "books" table has a title and those titles are displayed.', "[12:00]"),
    }
    draft = (
        '# Books\n\nThe table contains books {{1}}.\n'
        'Always look at the first title {{2}}.\n\n'
        'Select titles from the books table {{1}}:\n\n'
        '```sql\nSELECT title\nFROM books;\n```\n\nThis returns titles {{3}}.\n\n'
        'Use the next query {{1}}:\n\n'
        '```sql\nSELECT subtitle\nFROM books;\n```\n\nThis returns subtitles {{3}}.\n\n'
        'The title identifies the book {{3}}.\nThe data is shown as titles {{3}}.\n'
        'Each title comes from the books table {{1}}.'
    )
    saved = _retain_verified_note_claims(draft, sources, {})
    assert '```sql\nSELECT title\nFROM books;\n```' in saved
    assert 'This returns titles [12:00]' in saved
    assert 'subtitle' not in saved
    assert 'Use the next query' not in saved
    assert 'Always look' not in saved


def test_notes_checks_table_names_in_row_changes_and_nested_queries():
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    sources = {
        "1": ('Delete the "created" row where "artist_id" matches the "id" from the "artists" table.', "[08:05]"),
    }
    draft = (
        '# Removing a link\n\n'
        '`DELETE FROM "created" WHERE "artist_id" = (SELECT "id" FROM "artists");` removes the link {{1}}.'
    )
    assert '[08:05]' in _render_note_evidence(draft, sources, source_ids_only=True)
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(draft.replace('"artists"', '"artist"'), sources, source_ids_only=True)
    sources["1"] = (sources["1"][0].replace('"artists"', '"artist"'), "[08:05]")
    sources["2"] = ('FOREIGN KEY, artist_id, REFERENCES the "id" column in "artists."', "[08:05]")
    with pytest.raises(InvalidNoteEvidence, match="nearby schema name artists"):
        _render_note_evidence(
            draft.replace('"artists"', '"artist"'), sources, source_ids_only=True, passage_chunks={"1": 0, "2": 0},
        )
    assert "[08:05]" in _render_note_evidence(
        draft.replace("{{1}}", "{{1,2}}"), sources, source_ids_only=True, passage_chunks={"1": 0, "2": 0},
    )


def test_notes_render_cited_runnable_schema_and_view_examples():
    import sqlite3

    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    sources = {
        "1": ('Create the "visits" table with the "rider_id" column and an INTEGER type.', "[08:00]"),
        "2": ('Create a view called "rider_visits" that selects the "rider_id" column from "visits".', "[09:00]"),
    }
    draft = (
        "# Views\n\nCreate the visits table {{1}}:\n\n"
        "```sql\nCREATE TABLE visits (\n    rider_id INTEGER\n);\n```\n\n"
        "Create the rider visits view {{2}}:\n\n"
        "```sql\nCREATE VIEW rider_visits AS\nSELECT rider_id FROM visits;\n```"
    )
    markdown = _render_note_evidence(draft, sources, source_ids_only=True)
    with sqlite3.connect(":memory:") as db:
        for statement in re.findall(r"```sql\n(.*?)\n```", markdown, re.S):
            db.execute(statement)
        db.execute("INSERT INTO visits VALUES (12)")
        assert db.execute("SELECT rider_id FROM rider_visits").fetchall() == [(12,)]
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(
            draft.replace("SELECT rider_id FROM visits", "SELECT rider_count FROM visits"),
            sources,
            source_ids_only=True,
        )


@pytest.mark.parametrize("direct_markers", [False, True])
def test_sql_notes_validate_statements_after_comments_in_both_formats(direct_markers):
    import sqlite3
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence

    source = 'Create the "visits" table with the "label" column, then insert the value [08:15]; pending.'
    passages = {"3": (source, "[08:00]")}
    marker = "{{3}}" if direct_markers else "{{7}}"
    script = (
        "-- Demonstration from the caption\n"
        "CREATE TABLE visits (label TEXT);\n"
        "/* Parameter example */ INSERT INTO visits VALUES ('[08:15]; pending');"
    )

    def draft(code):
        markdown = f"# Setting up visits\n\nRun the shown statements {marker}:\n\n```sql\n{code}\n```"
        if direct_markers:
            return markdown
        return json.dumps({"markdown": markdown, "evidence": [{"ref": 7, "passage": 3, "quote": source}]})

    valid = _render_note_evidence(draft(script), passages, source_ids_only=direct_markers)
    assert script in valid
    with sqlite3.connect(":memory:") as db:
        db.executescript(re.search(r"```sql\n(.*?)\n```", valid, re.S)[1])
        assert db.execute("SELECT label FROM visits").fetchall() == [("[08:15]; pending",)]
    invalid = script + "\n-- The fictitious table is not in the source.\nDELETE FROM visitors;"
    with pytest.raises(InvalidNoteEvidence, match="identifier"):
        _render_note_evidence(draft(invalid), passages, source_ids_only=direct_markers)


def test_sqlite_notes_reject_reuse_and_orphan_claims():
    import sqlite3
    from backend.services.notes import InvalidNoteEvidence, _render_note_evidence, _retain_verified_note_claims

    source = {
        "1": ("SQLite demonstrates INTEGER PRIMARY KEY AUTOINCREMENT and the next automatic ID.", "[08:05]"),
        "2": ("With foreign keys enabled, SQLite checks the reference when deleting a parent row.", "[09:00]"),
    }
    with sqlite3.connect(":memory:") as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(
            "CREATE TABLE parent (id INTEGER PRIMARY KEY AUTOINCREMENT);"
            "CREATE TABLE child (parent_id REFERENCES parent(id) ON DELETE NO ACTION);"
            "INSERT INTO parent VALUES (7); DELETE FROM parent WHERE id=7;"
            "INSERT INTO parent VALUES (NULL); INSERT INTO child VALUES (8);"
        )
        assert db.execute("SELECT id FROM parent").fetchall() == [(8,)]
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute("DELETE FROM parent WHERE id=8")
    claims = [
        ("If the `id` column is defined with the `autoincrement` keyword in `CREATE TABLE`, "
         "SQLite instead reuses an ID that is not currently used.", 1, "AUTOINCREMENT"),
        ("`NO ACTION` allows deletion and leaves the foreign key value unchanged.", 2, "committed orphan"),
        ("`NO ACTION`: deletion is allowed and nothing happens to the referencing row.", 2, "committed orphan"),
        ("Specifying `AUTOINCREMENT` on `id INTEGER` instead reinserts an id that is not currently used.", 1, "AUTOINCREMENT"),
        ("By default SQLite assigns highest existing id plus one, while `AUTOINCREMENT` could reuse id 3.", 1, "AUTOINCREMENT"),
    ]
    for claim, ref, message in claims:
        with pytest.raises(InvalidNoteEvidence, match=message):
            _render_note_evidence(f"# SQLite examples\n\n{claim} {{{{{ref}}}}}", source, source_ids_only=True)
    valid = "# SQLite examples\n\nSQLite does not reuse a deleted ID with AUTOINCREMENT. {{1}}"
    assert "[08:05]" in _render_note_evidence(valid, source, source_ids_only=True)
    comparison = valid + (
        "\n\n| SQLite operation | Behavior |\n| --- | --- |\n"
        "| NO ACTION | Deletion is allowed and nothing happens to referencing rows {{2}} |\n"
        "| Foreign keys | SQLite checks the reference when deleting a parent row {{2}} |"
    )
    with pytest.raises(InvalidNoteEvidence, match="committed orphan"):
        _render_note_evidence(comparison, source, source_ids_only=True)
    recovered = _retain_verified_note_claims(comparison, source, {})
    assert "| SQLite operation | Behavior |\n| --- | --- |\n| Foreign keys |" in recovered
    assert "Deletion is allowed" not in recovered
