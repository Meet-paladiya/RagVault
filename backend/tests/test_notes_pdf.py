"""PDF layout tests for study notes and remedial notes generation."""
from types import SimpleNamespace

import fitz

from app.services.notes_service import (
    build_remedial_notes_pdf,
    build_single_file_notes_pdf,
)


def _assert_no_overlapping_spans(pdf_bytes: bytes, right_margin: float) -> fitz.Document:
    """Assert that no text spans on the same line overlap and none exceed the right margin."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    assert len(doc) >= 1

    for page_num, page in enumerate(doc, start=1):
        spans: list[tuple[tuple[float, float, float, float], str]] = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    if not span["text"].strip():
                        continue
                    bbox = span["bbox"]
                    assert bbox[2] <= right_margin + 2.0, (
                        f"Page {page_num} span overflowed right margin ({bbox[2]:.2f} > {right_margin}): {span['text']!r}"
                    )
                    spans.append((bbox, span["text"]))

        for idx in range(len(spans)):
            b1, t1 = spans[idx]
            ym1 = (b1[1] + b1[3]) / 2.0
            for jdx in range(idx + 1, len(spans)):
                b2, t2 = spans[jdx]
                ym2 = (b2[1] + b2[3]) / 2.0
                if abs(ym1 - ym2) < 2.0:
                    overlaps_x = b1[0] < b2[2] - 0.1 and b2[0] < b1[2] - 0.1
                    assert not overlaps_x, (
                        f"Page {page_num} horizontal overlap between {t1!r} {b1} and {t2!r} {b2}"
                    )
    return doc


def test_build_single_file_notes_pdf_no_starting_word_overlap():
    """Bold bullet prefixes and starting words must not overlap horizontally across all pages."""
    cards = [
        {
            "chapter": "Chapter 1: Deep Generative Models",
            "is_new_chapter": i == 1,
            "topic": f"Topic {i}: Variational Autoencoders & Latent Space Representation",
            "page": (i - 1) * 4 + 1,
            "page_end": i * 4,
            "summary": (
                "Variational Autoencoders learn a probabilistic mapping between input space and latent space. "
                "The encoder outputs mean and variance parameters rather than deterministic vectors. "
                "Sampling uses the reparameterization trick so gradients propagate smoothly during training. "
                "The ELBO objective balances reconstruction fidelity against KL divergence regularization."
            ),
            "key_points": [
                "**Encoder-Decoder Mapping**: Maps inputs to latent distributions z ~ N(mu, sigma^2).",
                "**ELBO Objective**: Maximizes reconstruction log-likelihood while minimizing KL divergence.",
                "**Batch Normalization (BN)**: Stabilizes training by normalizing layer inputs.",
                "**Posterior Collapse**: Occurs when the decoder ignores latent variables if KL dominates.",
                "Plain bullet without a colon label that still needs clear spacing after the bullet.",
            ],
        }
        for i in range(1, 20)
    ]

    pdf_bytes = build_single_file_notes_pdf(
        "lecture_notes_very_long_filename.pdf",
        cards,
        "Machine Learning Finals",
    )
    doc = _assert_no_overlapping_spans(pdf_bytes, right_margin=551.0)
    assert len(doc) >= 3
    full_text = "\n".join(page.get_text() for page in doc)
    assert "19. TOPIC 19:" in full_text
    assert "Pages 1-4" not in full_text
    assert "Pages 73-76" not in full_text
    assert "Posterior Collapse" in full_text


def test_build_remedial_notes_pdf_no_overlap():
    """Remedial quiz notes PDF wraps within margins without overlapping spans."""
    note = SimpleNamespace(
        title="Quiz Remedial Notes: Machine Learning & Deep Neural Networks Fundamentals",
        cards=[
            {
                "topic": "Missed Question 1: Backpropagation & Chain Rule",
                "summary": (
                    "Question: How are gradients propagated through hidden layers?\n"
                    "• Your Answer: Forward pass only\n"
                    "• Correct Answer: Reverse-mode automatic differentiation\n\n"
                    "Explanation: Gradients flow backward from the loss using the chain rule."
                ),
                "key_points": [
                    "Correct Answer: Reverse-mode automatic differentiation",
                ],
            }
        ],
    )

    pdf_bytes = build_remedial_notes_pdf(note)
    _assert_no_overlapping_spans(pdf_bytes, right_margin=595.3 - 54.0)


def test_generate_remedial_quiz_notes_omits_key_concept_duplicate(monkeypatch):
    """Remedial cards must not duplicate explanation under a 'Key Concept:' key point."""
    import asyncio
    from uuid import uuid4
    from unittest.mock import AsyncMock, MagicMock

    import app.services.notes_service as ns

    chat_id = str(uuid4())
    fake_quiz = SimpleNamespace(
        id=uuid4(),
        topic="Neural Networks",
        score=0.0,
        questions=[
            {
                "question": "What does backpropagation compute?",
                "user_answer": "a",
                "correct_option_id": "b",
                "options": [
                    {"id": "a", "text": "Forward activations"},
                    {"id": "b", "text": "Loss gradients"},
                ],
                "explanation": "Backpropagation computes gradients of the loss with respect to weights.",
            }
        ],
    )

    class DummyNote:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    fake_exec_res = MagicMock()
    fake_exec_res.scalar_one_or_none.return_value = fake_quiz

    fake_db = MagicMock()
    fake_db.execute = AsyncMock(return_value=fake_exec_res)
    fake_db.commit = AsyncMock()
    fake_db.refresh = AsyncMock()

    monkeypatch.setattr(ns, "select", lambda *a, **k: MagicMock())
    monkeypatch.setattr(ns, "desc", lambda *a, **k: MagicMock())
    monkeypatch.setattr(ns, "Quiz", SimpleNamespace(chat_id="chat_id", score=MagicMock(), created_at="created_at"), raising=False)
    monkeypatch.setattr(ns, "Note", DummyNote)

    import sys, types
    quiz_mod = types.ModuleType("app.models.quiz")
    quiz_mod.Quiz = SimpleNamespace(chat_id="chat_id", score=MagicMock(), created_at="created_at")
    monkeypatch.setitem(sys.modules, "app.models.quiz", quiz_mod)

    note = asyncio.run(ns.generate_remedial_quiz_notes(fake_db, chat_id))
    assert len(note.cards) == 1
    assert note.cards[0]["key_points"] == ["Correct Answer: Loss gradients"]
    assert all(not kp.startswith("Key Concept:") for kp in note.cards[0]["key_points"])


def test_generate_notes_batches_four_pages_across_all_pages(monkeypatch):
    """generate_notes must summarize every 4 consecutive pages across the entire document."""
    import asyncio
    from uuid import uuid4
    from unittest.mock import AsyncMock, MagicMock

    import app.services.notes_service as ns

    chat_id = str(uuid4())
    chunks = [
        {"text": f"Page {p} detailed educational content about neural networks.", "source": "notes.pdf", "page": p, "chunk_index": 0}
        for p in range(1, 11)
    ]

    recorded_batches: list[list[int]] = []

    def fake_build_prompt(filename, pages, current_chapter):
        recorded_batches.append([p["page"] for p in pages])
        return "prompt"

    async def fake_call_llm(prompt):
        idx = len(recorded_batches)
        return f'[{{"topic": "Section {idx}", "summary": "Summary {idx}.", "key_points": ["**Point {idx}**: Detail {idx}."], "tag": "Concept"}}]'

    class DummyNote:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    class DummyGate:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    fake_chat = SimpleNamespace(title="ML Course")
    fake_exec_res = MagicMock()
    fake_exec_res.scalar_one_or_none.return_value = fake_chat

    fake_db = MagicMock()
    fake_db.execute = AsyncMock(return_value=fake_exec_res)
    fake_db.commit = AsyncMock()
    fake_db.refresh = AsyncMock()

    monkeypatch.setattr(ns, "select", lambda *a, **k: MagicMock())
    monkeypatch.setattr(ns, "Chat", SimpleNamespace(id="id"))
    monkeypatch.setattr(ns, "_get_file_chunks", lambda cid: {"notes.pdf": chunks})
    monkeypatch.setattr(ns, "_build_continuous_section_prompt", fake_build_prompt)
    monkeypatch.setattr(ns, "_call_llm_json", fake_call_llm)
    monkeypatch.setattr(ns, "ollama_generation_gate", DummyGate())
    monkeypatch.setattr(ns, "Note", DummyNote)

    note = asyncio.run(ns.generate_notes(fake_db, chat_id))

    assert recorded_batches == [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10]]
    assert len(note.cards) == 3
    assert [(c["page"], c["page_end"]) for c in note.cards] == [(1, 4), (5, 8), (9, 10)]


def test_generate_notes_rejects_template_echo_and_uses_real_content(monkeypatch):
    """If the LLM echoes schema example text instead of the uploaded PDF, reject it and use real fallback content."""
    import asyncio
    from uuid import uuid4
    from unittest.mock import AsyncMock, MagicMock

    import app.services.notes_service as ns

    chat_id = str(uuid4())
    chunks = [
        {
            "text": (
                "Task & Domain Similarity\n"
                "Cross-Domain Transfer: Data differs in distribution or modality and requires domain adaptation.\n"
                "Pre-Trained Architectures: ResNet uses residual connections while BERT captures long-range context.\n"
                "Transfer Workflow: Freeze early feature layers and fine-tune upper task-specific heads."
            ),
            "source": "Transfer_Learning.pdf",
            "page": p,
            "chunk_index": 0,
        }
        for p in range(1, 5)
    ]

    async def fake_echo_llm(prompt):
        return (
            '[{"chapter": "Chapter 6: Deep Generative Models", '
            '"topic": "Variational Autoencoders & Latent Distribution", '
            '"summary": "Dense 1-2 sentence overview capturing the core mathematical mechanisms.", '
            '"key_points": ["**Encoder-Decoder Mapping**: Maps inputs to latent space."]}]'
        )

    class DummyNote:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    class DummyGate:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    fake_exec_res = MagicMock()
    fake_exec_res.scalar_one_or_none.return_value = SimpleNamespace(title="ML Notes")

    fake_db = MagicMock()
    fake_db.execute = AsyncMock(return_value=fake_exec_res)
    fake_db.commit = AsyncMock()
    fake_db.refresh = AsyncMock()

    monkeypatch.setattr(ns, "select", lambda *a, **k: MagicMock())
    monkeypatch.setattr(ns, "Chat", SimpleNamespace(id="id"))
    monkeypatch.setattr(ns, "_get_file_chunks", lambda cid: {"Transfer_Learning.pdf": chunks})
    monkeypatch.setattr(ns, "_call_llm_json", fake_echo_llm)
    monkeypatch.setattr(ns, "ollama_generation_gate", DummyGate())
    monkeypatch.setattr(ns, "Note", DummyNote)

    note = asyncio.run(ns.generate_notes(fake_db, chat_id))
    assert len(note.cards) == 1
    card = note.cards[0]
    assert "Variational Autoencoders" not in card["topic"]
    assert "Transfer" in card["summary"] or "Domain" in card["summary"]
    assert len(card["key_points"]) >= 2
