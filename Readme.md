# AI Research Report Generator (LangGraph)

Generates a research report on a topic using LangGraph, Groq and Tavily.

> **Level 1:** a simple version for learning the core LangGraph workflow.
> For the full-stack version, see [my advanced report generator](https://github.com/kondasettisiddhardha/CiteBolt_AI_Report_Generator).

## How it works

## How it works
router -> research (Tavily) -> orchestrator (planner) -> parallel writers (Send) -> reducer

## Files
- `Report_langgraph.ipynb`: basic version
- `Report_langgraph_tavily.ipynb`: with web research
- `Report_with_Image.ipynb`: with Mermaid diagrams
- `backend.py`: LangGraph backend (no diagrams)
- `streamlit_code.py`: web interface
- `reports/`: saved reports

## Setup (Windows)
1. Install Python 3.12
2. `python -m venv myenv`
3. `myenv\Scripts\activate`
4. `pip install -r requirements.txt`
5. Copy `.env.example` to `.env` and add your own API keys

## Run
`streamlit run streamlit_code.py`

## Note
Uses Groq's `openai/gpt-oss-20b`. To stay within free tier limits, writers run one at a time with a pause, so a report takes a while.

