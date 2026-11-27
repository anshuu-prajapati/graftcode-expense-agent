# Expense Agent: a Python backend as MCP tools through Graftcode

**An AI finance assistant that answers questions like *"Anything suspicious in our expenses?"* or *"Mark the Marriott invoice as paid and tell me what's still unpaid"* by calling a Python expense-tracking backend directly.**

The backend is a plain Python class. **Graftcode Gateway** exposes its public static methods as an MCP endpoint, and the agent discovers and calls them at runtime.
**No hand-written API, REST routes, OpenAPI spec, tool JSON schemas or tool wrapper functions were needed.**

![Agent working: real run](docs/agent-demo.png)

🌐 **Live site:** https://anshuu-prajapati.github.io/graftcode-expense-agent/ (demo video and a real-time 3D animation)

🎬 **Demo video (2.5 min, 3D animated, with narration):** [watch on the site](https://anshuu-prajapati.github.io/graftcode-expense-agent/#video) · [docs/demo-video.mp4](docs/demo-video.mp4)

`#BuildWithGraftCode`

---

## What it does

Expense Agent keeps track of a small team's expenses and vendor invoices. You talk to it in plain English, and it:

- records expenses and invoices ("Add a $45 Figma invoice FG-901 under software")
- answers questions ("Give me this month's expense summary")
- **finds problems**: duplicate invoice numbers and amounts that are statistical outliers for their category ("Anything suspicious?")
- runs multi-step tasks ("Mark the Marriott invoice as paid and tell me what is still unpaid"). In the run above it chained `list_expenses → mark_paid → list_expenses` on its own.

## How Graftcode is used

### 1. Backend: plain business logic
[services/expense-service/expense_service.py](services/expense-service/expense_service.py) is a single class with public static methods, type hints and docstrings. It has no MCP annotations, no framework, and no HTTP code:

```python
class ExpenseService:
    @staticmethod
    def flag_anomalies(z_threshold: float = 2.0) -> str:
        """Find suspicious expenses: duplicate invoice numbers from the same vendor,
        and amounts that are statistical outliers within their category."""
        ...
```

### 2. Graftcode Gateway turns the methods into MCP endpoints
```bash
gg --modules ./expense-service/ --runtime python      # see Dockerfile
```
The gateway publishes every public method as an MCP tool at `POST /mcp` (Streamable HTTP):

| Backend method (exposed as an MCP tool) | What it does |
|---|---|
| `ExpenseService.add_expense(vendor, amount, category, spent_on, note, invoice_no, currency)` | Record an expense or invoice |
| `ExpenseService.list_expenses(start_date, end_date, category, vendor, status, limit)` | Filtered listing |
| `ExpenseService.mark_paid(expense_id)` | Mark an invoice as paid |
| `ExpenseService.delete_expense(expense_id)` | Delete a record |
| `ExpenseService.monthly_summary(month)` | Totals by category, top vendors, unpaid balance |
| `ExpenseService.flag_anomalies(z_threshold)` | Duplicate invoices and outlier amounts |
| `ExpenseService.list_categories()` | Allowed categories |

The gateway derives each tool's input schema from the Python **type hints** and its description from the **docstring**. You can browse all of them in **Graftcode Vision** at `http://localhost/GV`.

### 3. The agent calls them over MCP, with no wrappers
[agent/agent.py](agent/agent.py) knows nothing about expenses. At startup it asks the gateway for its tools and hands them to the LLM unchanged:

```python
async with streamable_http_client(MCP_URL) as (read, write):          # Graftcode MCP endpoint
    async with ClientSession(read, write) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools                      # 7 tools, discovered at runtime
        ...
        # when the LLM requests a tool call, it is forwarded straight back to the gateway:
        result = await session.call_tool(tool_call.name, tool_call.args)  # → ExpenseService.<method>()
```

```
User ──chat──▶ Agent ◀──tool calls──▶ LLM (Groq or Claude)
                 │
                 │  MCP: initialize · tools/list · tools/call   (POST /mcp)
                 ▼
        Graftcode Gateway ──in-process──▶ ExpenseService (Python) ──▶ SQLite
```

**What you gain:** add a new public static method, rebuild the gateway, and the agent picks it up as a new tool the next time it starts. No agent changes are needed.

> **Note.** The gateway marks every method parameter as required. The agent therefore fills any argument the model leaves out with a neutral value from the published schema (`""` or `0`), and the backend treats those values as "use the default". This works generically from the schema. It is not per-tool code.

## Setup

**Prerequisites:** Docker, Python 3.10+, and a Groq API key (free at console.groq.com) or an Anthropic API key.

**1. Get the code and install the agent's dependencies**
```bash
git clone https://github.com/anshuu-prajapati/graftcode-expense-agent && cd graftcode-expense-agent
pip install -r agent/requirements.txt
```

**2. Set up `.env`**
```bash
cp .env.example .env
```
| Variable | Value |
|---|---|
| `GC_PROJECT_KEY` | Project Key from the [Graftcode Portal](https://portal.graftcode.com) (optional for local use) |
| `GRAFTCODE_MCP_URL` | `http://localhost:80/mcp` |
| `LLM_PROVIDER` | `groq` or `anthropic` |
| `LLM_MODEL` | e.g. `openai/gpt-oss-120b` (Groq) or `claude-opus-5-5` (Anthropic) |
| `LLM_API_KEY` | your Groq or Anthropic key |

**3. Run the backend on Graftcode Gateway**
```bash
docker compose up --build
```
- Health check: `http://localhost/status`
- Graftcode Vision (browse the generated methods): `http://localhost/GV`
- MCP endpoint: `http://localhost/mcp`

Optional: load demo data, which includes a duplicate invoice and an outlier for the agent to find:
```bash
# macOS/Linux
EXPENSE_DB_PATH=data/expenses.db python scripts/seed_demo_data.py
# Windows PowerShell
$env:EXPENSE_DB_PATH="data/expenses.db"; python scripts/seed_demo_data.py
```

**4. Connect the agent**
```bash
python agent/agent.py
```

**5. Try an example prompt**
```
you> Anything suspicious in our expenses?
  -> flag_anomalies({'z_threshold': 0})
| 12 | Duplicate invoice | Invoice INV-7781 from AWS already recorded as ID 1 |
| 9  | Outlier amount    | $2,140.00 at Marriott is 2.2σ above the travel-category average (≈ $444.57) |
```
Other prompts to try: *"Give me this month's expense summary"*, *"Add a $45 Figma invoice FG-901 under software"*, *"Mark the Marriott invoice as paid and tell me what is still unpaid this month"*.

### Using other MCP clients
The same endpoint works in any MCP client. Ready-made configs are in [mcp-config/](mcp-config/):
- Cursor: [cursor.json](mcp-config/cursor.json)
- Claude Desktop, via `mcp-remote`: [claude-desktop.json](mcp-config/claude-desktop.json)
- Claude Code: [claude-code.sh](mcp-config/claude-code.sh)

## Security
- Keys live only in `.env`, which is listed in [.gitignore](.gitignore). [.env.example](.env.example) contains empty placeholders only.
- The Docker image never contains a key. `GC_PROJECT_KEY` is injected at runtime through `env_file`.
- No Graftcode Project Keys or LLM API keys appear anywhere in the code or the commit history.

## Tech stack
| Layer | Tech |
|---|---|
| Backend | Python 3, SQLite (standard library only) |
| Backend → MCP | **Graftcode Gateway** (`gg`), run in Docker |
| Agent | Python, MCP Python SDK (Streamable HTTP client) |
| LLM | **Groq** (`openai/gpt-oss-120b`) by default; **Claude** (`claude-opus-5-5`) via the Anthropic SDK tool runner as an alternative |
| Demo video & site | Three.js scene ([docs/animation.html](docs/animation.html)) rendered frame by frame with Playwright + ffmpeg ([video/render.py](video/render.py)), Windows TTS narration; GitHub Pages from `docs/` |

## Project structure
```
services/expense-service/   backend module run by Graftcode Gateway
  expense_service.py          ExpenseService: 7 public static methods
  pyproject.toml
agent/
  agent.py                    MCP client + LLM tool loop (Groq / Claude)
  requirements.txt
mcp-config/                 configs for Cursor, Claude Desktop, Claude Code
scripts/seed_demo_data.py   sample data with a duplicate invoice and an outlier
docs/                       GitHub Pages site: index.html, animation.html (3D scene), demo-video.mp4, screenshot
video/render.py             renders docs/animation.html to the MP4 with narration
Dockerfile, docker-compose.yml, .env.example
```
