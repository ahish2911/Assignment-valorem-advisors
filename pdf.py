"""Annual Report Q&A - simple version (one file).

How to run:
    pip install pymupdf flask python-dotenv openai anthropic google-genai
    Create a file named .env next to this file:
        LLM_PROVIDER=gemini          (or openai / anthropic)
        GEMINI_API_KEY=your_key      (or OPENAI_API_KEY / ANTHROPIC_API_KEY)
    python annual_report_qa_simple.py
    Open http://localhost:5001

Steps in this file:
    1. Read the PDF with PyMuPDF (text + tables)
    2. Cut it into chunks (tables are never cut in the middle)
    3. Let the AI choose what to read (no keyword search)
    4. Ask the AI (OpenAI / Gemini / Anthropic - chosen in .env)
    5. Check the AI's quotes. If they are not real, say "not found"
    6. Show everything on a web page (Flask)
"""
import json
import os
import re

import fitz  # this is PyMuPDF
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template_string, request

load_dotenv()

NOT_FOUND = "Information not found in the provided document"

TEXT_MAX = 1800    # biggest normal-text chunk (characters)
TABLE_MAX = 7000   # a table smaller than this is kept in one piece
ROW_GAP = 3        # words this close in height are on the same row
CELL_GAP = 9       # a bigger horizontal gap starts a new table cell
COL_GAP = 22       # numbers closer than this belong to the same column


# ----------------------------------------------------------------------
# STEP 1: READ THE PDF
# ----------------------------------------------------------------------

def is_number(text):
    text = text.strip()
    if text in ["-", "–", "—"]:
        return True
    return re.match(r"^\(?[-+]?[\d,]*\.?\d+\)?%?$", text) is not None


def clean_cell(cell):
    cell = str(cell or "")
    cell = re.sub(r"\s+", " ", cell)
    return cell.replace("|", "/").strip()


def make_markdown(rows):
    """Turn a list of rows into a text table like:  | Item | 2024 | 2023 |"""
    clean_rows = []
    for row in rows:
        cells = [clean_cell(c) for c in row]
        if any(cells):
            clean_rows.append(cells)
    if len(clean_rows) == 0:
        return ""

    width = max(len(r) for r in clean_rows)
    for r in clean_rows:
        while len(r) < width:
            r.append("")

    keep = []  # columns that are not completely empty
    for i in range(width):
        if any(r[i] for r in clean_rows):
            keep.append(i)

    lines = []
    for n, r in enumerate(clean_rows):
        lines.append("| " + " | ".join(r[i] for i in keep) + " |")
        if n == 0:
            lines.append("|" + "---|" * len(keep))
    return "\n".join(lines)


def inside_box(rect, box, pad=2):
    """Is the middle of rect inside box?"""
    cx = (rect[0] + rect[2]) / 2
    cy = (rect[1] + rect[3]) / 2
    return box[0] - pad <= cx <= box[2] + pad and box[1] - pad <= cy <= box[3] + pad


def inside_any_box(rect, boxes, pad=2):
    for box in boxes:
        if inside_box(rect, box, pad):
            return True
    return False


def words_to_rows(words):
    """Group words into rows (same height), then into cells (big gaps split cells)."""
    words = sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0]))

    lines = []
    last_y = None
    for w in words:
        y = (w[1] + w[3]) / 2
        if last_y is None or abs(y - last_y) > ROW_GAP:
            lines.append([])
            last_y = y
        lines[-1].append(w)

    rows = []
    for line in lines:
        line.sort(key=lambda w: w[0])
        cells = []
        for w in line:
            if len(cells) > 0 and w[0] - cells[-1]["x1"] <= CELL_GAP:
                cells[-1]["text"] += " " + w[4]
                cells[-1]["x1"] = max(cells[-1]["x1"], w[2])
                cells[-1]["y0"] = min(cells[-1]["y0"], w[1])
                cells[-1]["y1"] = max(cells[-1]["y1"], w[3])
            else:
                cells.append({"text": w[4], "x0": w[0], "x1": w[2], "y0": w[1], "y1": w[3]})
        rows.append(cells)
    return rows


def is_table_row(cells):
    """A table row has 2+ cells and a number after the first cell."""
    if len(cells) < 2:
        return False
    for cell in cells[1:]:
        if is_number(cell["text"]):
            return True
    return False


def find_columns(values):
    """Group right-edge positions of numbers into columns."""
    values = sorted(values)
    groups = []
    for v in values:
        if len(groups) > 0 and v - groups[-1][-1] <= COL_GAP:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def region_to_markdown(rows):
    xs = []
    for row in rows:
        for cell in row[1:]:
            if is_number(cell["text"]):
                xs.append(cell["x1"])
    columns = find_columns(xs)

    table = []
    for row in rows:
        label_parts = []
        values = [""] * len(columns)
        for i, cell in enumerate(row):
            best = None
            best_distance = 99999
            for c in range(len(columns)):
                distance = abs(columns[c] - cell["x1"])
                if distance < best_distance:
                    best = c
                    best_distance = distance
            if i > 0 and best is not None and best_distance <= COL_GAP:
                values[best] = (values[best] + " " + cell["text"]).strip()
            else:
                label_parts.append(cell["text"])
        table.append([" ".join(label_parts)] + values)
    return make_markdown(table)


def find_borderless_tables(page, skip_boxes):
    """Find tables that have no drawn lines, using word positions."""
    words = []
    for w in page.get_text("words"):
        if not inside_any_box(w[:4], skip_boxes):
            words.append(w)
    rows = words_to_rows(words)

    found = []
    i = 0
    while i < len(rows):
        if not is_table_row(rows[i]):
            i += 1
            continue

        start = i
        region = [rows[i]]
        pending = None  # one short label row (like "ASSETS") is allowed inside a table
        j = i + 1
        while j < len(rows):
            if is_table_row(rows[j]):
                if pending is not None:
                    region.append(pending)
                    pending = None
                region.append(rows[j])
            elif pending is None and sum(len(c["text"]) for c in rows[j]) < 90:
                pending = rows[j]
            else:
                break
            j += 1

        table_rows = 0
        for r in region:
            if is_table_row(r):
                table_rows += 1

        if table_rows >= 3:
            header_rows = []
            for r in rows[max(0, start - 2):start]:
                if len(r) >= 2:
                    header_rows.append(r)
            region = header_rows + region

            x0 = min(c["x0"] for r in region for c in r)
            y0 = min(c["y0"] for r in region for c in r)
            x1 = max(c["x1"] for r in region for c in r)
            y1 = max(c["y1"] for r in region for c in r)
            markdown = region_to_markdown(region)
            if markdown != "":
                found.append(((x0, y0, x1, y1), markdown))
        i = max(j, i + 1)
    return found


def find_body_font_size(doc):
    counts = {}
    for page in doc:
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    size = round(span["size"])
                    counts[size] = counts.get(size, 0) + len(span["text"].strip())
    if len(counts) == 0:
        return 10
    return max(counts, key=counts.get)


def read_block(block):
    """Return (text, biggest font size, is_bold) of a text block."""
    lines = []
    biggest = 0
    bold = False
    for line in block["lines"]:
        text = ""
        for span in line["spans"]:
            text += span["text"]
            if span["text"].strip() != "":
                biggest = max(biggest, span["size"])
                if span["flags"] & 16:
                    bold = True
        if text.strip() != "":
            lines.append(text.strip())
    return "\n".join(lines), biggest, bold


def is_heading(text, size, bold, body_size):
    if len(text) >= 100 or "\n" in text:
        return False
    if size >= body_size + 2:
        return True
    if bold and size >= body_size and len(text) < 70 and not text.endswith(".") and not is_number(text):
        return True
    return False


def extract_pdf(path):
    """Return a list of pieces: {"page", "kind" (text/table), "section", "text"}"""
    doc = fitz.open(path)
    body_size = find_body_font_size(doc)
    pieces = []
    section = "Front matter"
    page_number = 0

    for page in doc:
        page_number += 1
        items = []   # each item: (y, x, kind, text, size, bold)
        boxes = []   # areas already used by tables

        # tables with drawn lines
        try:
            for table in page.find_tables().tables:
                if table.row_count >= 2 and table.col_count >= 2:
                    markdown = make_markdown(table.extract())
                    if markdown != "":
                        boxes.append(tuple(table.bbox))
                        items.append((table.bbox[1], table.bbox[0], "table", markdown, 0, False))
        except Exception:
            pass

        # tables without lines
        for box, markdown in find_borderless_tables(page, boxes):
            boxes.append(box)
            items.append((box[1], box[0], "table", markdown, 0, False))

        # normal text (skip text that is inside a table)
        for block in page.get_text("dict", sort=True)["blocks"]:
            if block["type"] != 0:
                continue
            if inside_any_box(block["bbox"], boxes, 3):
                continue
            text, size, bold = read_block(block)
            if text != "":
                items.append((block["bbox"][1], block["bbox"][0], "text", text, size, bold))

        # put everything in reading order (top to bottom)
        items.sort(key=lambda item: (round(item[0]), item[1]))
        for y, x, kind, text, size, bold in items:
            if kind == "text" and is_heading(text, size, bold, body_size):
                section = text
            pieces.append({"page": page_number, "kind": kind, "section": section, "text": text})

    doc.close()
    return pieces


# ----------------------------------------------------------------------
# STEP 2: CUT INTO CHUNKS
# A chunk is: {"section": ..., "kind": "text"/"table", "parts": [(page, text), ...]}
# ----------------------------------------------------------------------

def chunk_text(chunk):
    texts = []
    for page, text in chunk["parts"]:
        texts.append(text)
    return "\n\n".join(texts)


def chunk_pages(chunk):
    pages = []
    for page, text in chunk["parts"]:
        if page not in pages:
            pages.append(page)
    return sorted(pages)


def page_label(chunk):
    pages = chunk_pages(chunk)
    if len(pages) == 1:
        return str(pages[0])
    return str(pages[0]) + "-" + str(pages[-1])


def split_big_table(markdown):
    """Split a very long table by rows. The header is repeated in every piece."""
    lines = markdown.split("\n")
    header = lines[:2]
    pieces = []
    current = []
    size = 0
    for line in lines[2:]:
        if len(current) > 0 and size + len(line) > TABLE_MAX:
            pieces.append("\n".join(header + current))
            current = []
            size = 0
        current.append(line)
        size += len(line) + 1
    if len(current) > 0:
        pieces.append("\n".join(header + current))
    return pieces


def build_chunks(pieces):
    chunks = []
    current = None

    for piece in pieces:
        if piece["kind"] == "table":
            if current is not None:
                chunks.append(current)
                current = None
            if len(piece["text"]) <= TABLE_MAX:
                table_parts = [piece["text"]]
            else:
                table_parts = split_big_table(piece["text"])
            for part in table_parts:
                chunks.append({"section": piece["section"], "kind": "table",
                               "parts": [(piece["page"], part)]})
        else:
            too_big = current is not None and len(chunk_text(current)) + len(piece["text"]) > TEXT_MAX
            new_section = current is not None and current["section"] != piece["section"]
            if current is None or too_big or new_section:
                if current is not None:
                    chunks.append(current)
                current = {"section": piece["section"], "kind": "text", "parts": []}
            current["parts"].append((piece["page"], piece["text"]))

    if current is not None:
        chunks.append(current)
    return chunks


# ----------------------------------------------------------------------
# STEP 3: DECIDE WHAT THE AI READS (no keyword search - the AI decides)
#   Small report  -> send the whole extracted report to the AI.
#   Big report    -> first send the AI a short outline (one line per chunk) and let it
#                    pick the chunks it needs, then send only those chunks.
# ----------------------------------------------------------------------

ROUTER_PROMPT = """You help find information in an annual report.
You get an OUTLINE of the report: one line per chunk (id | page | type | section | start of text)
and a QUESTION. Choose the chunks most likely to contain the answer (up to 10).
Prefer table chunks when the question asks for figures. Include the chunks that hold the
column headers (periods, units) if they are needed to read the figures.
Reply with JSON only: {"ids": ["S3", "S10"]}"""


def label_chunks(chunks):
    """Give every chunk a label: S1, S2, S3 ..."""
    labeled = {}
    for i, chunk in enumerate(chunks):
        labeled["S" + str(i + 1)] = chunk
    return labeled


def pick_chunks_with_ai(question, labeled):
    outline = ""
    for label, chunk in labeled.items():
        preview = chunk_text(chunk)[:120].replace("\n", " ")
        outline += label + " | page " + page_label(chunk) + " | " + chunk["kind"] + " | "
        outline += chunk["section"] + " | " + preview + "\n"

    reply = call_llm(ROUTER_PROMPT, "OUTLINE:\n" + outline + "\nQUESTION: " + question)
    ids = read_json(reply).get("ids", [])

    picked = {}
    for label in labeled:            # keep the original report order
        if label in ids:
            picked[label] = labeled[label]
    return picked


# ----------------------------------------------------------------------
# STEP 4: TALK TO THE AI
# Each provider has one small function. LLM_PROVIDER in .env picks which one runs.
# The rest of the program only calls call_llm(), so it never changes.
# ----------------------------------------------------------------------

def ask_openai(system, user):
    from openai import OpenAI
    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    reply = client.chat.completions.create(
        model=os.getenv("OPENAI_MODEL", "gpt-4.1"),
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": user}],
    )
    return reply.choices[0].message.content


def ask_gemini(system, user):
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    reply = client.models.generate_content(
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        contents=user,
        config=types.GenerateContentConfig(
            system_instruction=system, temperature=0, response_mime_type="application/json"),
    )
    return reply.text


def ask_anthropic(system, user):
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    reply = client.messages.create(
        model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
        max_tokens=2048,
        temperature=0,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    text = ""
    for block in reply.content:
        if block.type == "text":
            text += block.text
    return text


PROVIDERS = {"openai": ask_openai, "gemini": ask_gemini, "anthropic": ask_anthropic}


def call_llm(system, user):
    name = os.getenv("LLM_PROVIDER", "").strip().lower()
    if name not in PROVIDERS:
        raise Exception("Set LLM_PROVIDER in .env to openai, gemini or anthropic (now: '" + name + "')")
    return PROVIDERS[name](system, user)


# ----------------------------------------------------------------------
# STEP 5: ANSWER + CHECK THE QUOTES
# ----------------------------------------------------------------------

SYSTEM_PROMPT = """You are an audit assistant answering questions about ONE corporate annual report.
Use ONLY the numbered SOURCES provided. Never use outside or prior knowledge.

Rules:
1. If the sources do not clearly contain the answer, or the answer is ambiguous, set "found": false.
2. Every claim must have a citation. A citation has the source id (like "S2") and an "excerpt"
   copied CHARACTER-FOR-CHARACTER from that source (a sentence, or the exact table row(s),
   with the header row when the column matters). Never paraphrase an excerpt.
3. For tables, give the figure with its period/column (e.g. FY2024 vs FY2023) and units
   (e.g. crore / million) exactly as shown in the source.
4. Do not calculate or guess values that are not printed.

Reply with JSON only:
{"found": true or false, "answer": "<short answer>", "citations": [{"source": "S1", "excerpt": "<exact text>"}]}"""


def normalize(text):
    """Lowercase and remove spaces/table symbols so quotes can be compared fairly."""
    return re.sub(r"[\s|:\-]+", " ", text.lower()).strip()


def read_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            return json.loads(match.group())
        return {}


def not_found(note=""):
    return {"found": False, "answer": NOT_FOUND, "citations": [], "note": note}


def answer_question(question):
    labeled = label_chunks(STATE["chunks"])

    total_chars = 0
    for chunk in STATE["chunks"]:
        total_chars += len(chunk_text(chunk))

    if total_chars <= int(os.getenv("FULL_DOC_CHARS", 400000)):
        sources = labeled                                  # small report: AI reads everything
    else:
        sources = pick_chunks_with_ai(question, labeled)   # big report: AI picks the chunks
    if len(sources) == 0:
        return not_found("The AI could not find a relevant part of the report.")

    pages = []
    context = ""
    for label, chunk in sources.items():
        context += "[" + label + "] Section: " + chunk["section"] + " | Page(s): " + page_label(chunk)
        context += " | Type: " + chunk["kind"] + "\n" + chunk_text(chunk) + "\n\n"
        pages += chunk_pages(chunk)
    print("Question:", question, "| chunks sent:", len(sources), "| pages:", sorted(set(pages))[:30])

    reply = call_llm(SYSTEM_PROMPT, "SOURCES:\n" + context + "\nQUESTION: " + question)
    try:
        data = read_json(reply)
    except Exception:
        return not_found("The AI reply could not be read.")

    if not data.get("found"):
        return not_found()

    # check every quote: it must really exist in the source it points to
    good_citations = []
    for citation in data.get("citations", []):
        chunk = sources.get(str(citation.get("source", "")).strip())
        quote = str(citation.get("excerpt", "")).strip()
        if chunk is None or quote == "":
            continue
        for page, text in chunk["parts"]:
            if normalize(quote) in normalize(text):
                # the page number comes from our code, not from the AI
                good_citations.append({"page": page, "section": chunk["section"],
                                       "type": chunk["kind"], "excerpt": quote})
                break

    if len(good_citations) == 0:
        return not_found("The AI's quotes could not be verified, so its answer was not shown.")
    return {"found": True, "answer": data.get("answer", ""), "citations": good_citations, "note": ""}


# ----------------------------------------------------------------------
# STEP 6: THE WEB PAGE
# ----------------------------------------------------------------------

HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Annual Report Q&A</title>
<style>
 body{font-family:system-ui,sans-serif;background:#f5f7fa;color:#1c2330;margin:0}
 main{max-width:900px;margin:2rem auto;padding:0 1rem}
 h1{font-size:1.4rem;margin:0 0 .25rem} .sub{color:#566;font-size:.85rem;margin-bottom:1rem}
 .card{background:#fff;border-radius:8px;box-shadow:0 1px 3px #0002;padding:1rem;margin-bottom:1rem}
 input[type=text]{width:100%;padding:.6rem;border:1px solid #ccd;border-radius:6px;box-sizing:border-box}
 button{padding:.55rem 1rem;border:0;border-radius:6px;background:#0b5fff;color:#fff;cursor:pointer;margin-top:.5rem}
 .muted{color:#566;font-size:.85rem} .err{color:#b00020} .nf{color:#9a5b00;font-weight:600}
 .cit{border-left:3px solid #0b5fff;padding:.4rem .8rem;margin:.6rem 0;background:#f2f6ff}
 pre{white-space:pre-wrap;overflow-x:auto;margin:.3rem 0 0;font-size:.82rem}
</style></head><body><main>
<h1>Annual Report Q&amp;A</h1>
<div class="sub">AI provider: <b>{{ provider }}</b> (set in .env)</div>

<div class="card"><b>1. Upload the annual report (PDF)</b><br>
 <input type="file" id="pdf" accept="application/pdf">
 <button onclick="uploadPdf()">Upload</button>
 <div id="upload_status" class="muted"></div></div>

<div class="card"><b>2. Ask a question</b>
 <input type="text" id="question" placeholder="e.g. What was total revenue in FY2024 and FY2023?">
 <button onclick="askQuestion()">Ask</button></div>

<div id="result"></div>

<script>
function byId(id) { return document.getElementById(id); }

function uploadPdf() {
  var file = byId('pdf').files[0];
  if (!file) { byId('upload_status').textContent = 'Choose a PDF first.'; return; }
  byId('upload_status').className = 'muted';
  byId('upload_status').textContent = 'Reading the PDF... big reports can take a minute.';
  var form = new FormData();
  form.append('pdf', file);
  fetch('/upload', {method: 'POST', body: form})
    .then(function (r) { return r.json(); })
    .then(function (j) {
      if (j.error) {
        byId('upload_status').className = 'err';
        byId('upload_status').textContent = j.error;
      } else {
        byId('upload_status').textContent = 'Done: ' + j.pages + ' pages, ' + j.chunks + ' chunks (' + j.tables + ' table chunks).';
      }
    })
    .catch(function (e) {
      byId('upload_status').className = 'err';
      byId('upload_status').textContent = 'Upload failed: ' + e;
    });
}

function askQuestion() {
  var question = byId('question').value.trim();
  if (!question) { return; }
  byId('result').innerHTML = '<div class="card muted">Thinking...</div>';
  fetch('/ask', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({question: question})
  })
    .then(function (r) { return r.json(); })
    .then(function (j) {
      if (j.error) { showError(j.error); } else { showAnswer(j); }
    })
    .catch(function (e) { showError('Request failed: ' + e); });
}

function showError(message) {
  var box = document.createElement('div');
  box.className = 'card err';
  box.textContent = message;
  byId('result').innerHTML = '';
  byId('result').appendChild(box);
}

function showAnswer(j) {
  var card = document.createElement('div');
  card.className = 'card';

  var answer = document.createElement('div');
  answer.textContent = j.answer;
  if (!j.found) { answer.className = 'nf'; }
  card.appendChild(answer);

  if (j.note) {
    var note = document.createElement('div');
    note.className = 'muted';
    note.textContent = j.note;
    card.appendChild(note);
  }

  for (var i = 0; i < j.citations.length; i++) {
    var c = j.citations[i];
    var box = document.createElement('div');
    box.className = 'cit';
    var title = document.createElement('b');
    title.textContent = 'Page ' + c.page + ' | ' + c.section + ' | ' + c.type;
    var quote = document.createElement('pre');
    quote.textContent = c.excerpt;
    box.appendChild(title);
    box.appendChild(quote);
    card.appendChild(box);
  }

  byId('result').innerHTML = '';
  byId('result').appendChild(card);
}
</script></main></body></html>
'''


# ----------------------------------------------------------------------
# STEP 7: THE WEB SERVER (Flask)
# ----------------------------------------------------------------------

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024   # allow PDFs up to 200 MB
os.makedirs("uploads", exist_ok=True)

STATE = {"chunks": [], "doc": ""}


@app.route("/")
def home():
    provider = os.getenv("LLM_PROVIDER", "(not set)")
    return render_template_string(HTML, provider=provider)


@app.route("/upload", methods=["POST"])
def upload():
    file = request.files.get("pdf")
    if file is None or not file.filename.lower().endswith(".pdf"):
        return jsonify(error="Please upload a PDF file."), 400

    path = os.path.join("uploads", "report.pdf")
    file.save(path)

    pieces = extract_pdf(path)
    chunks = build_chunks(pieces)
    if len(chunks) == 0:
        return jsonify(error="No text found in this PDF (it may be a scanned image)."), 400

    STATE["chunks"] = chunks
    STATE["doc"] = file.filename

    table_count = 0
    last_page = 0
    for chunk in chunks:
        if chunk["kind"] == "table":
            table_count += 1
        last_page = max(last_page, max(chunk_pages(chunk)))
    return jsonify(doc=file.filename, chunks=len(chunks), tables=table_count, pages=last_page)


@app.route("/ask", methods=["POST"])
def ask():
    data = request.get_json(silent=True) or {}
    question = data.get("question", "").strip()
    if question == "":
        return jsonify(error="Please type a question."), 400
    if len(STATE["chunks"]) == 0:
        return jsonify(error="Upload an annual report first."), 400
    try:
        return jsonify(answer_question(question))
    except Exception as e:
        return jsonify(error="Problem while asking the AI: " + str(e)), 500


if __name__ == "__main__":
    app.run(port=5001, debug=False)
