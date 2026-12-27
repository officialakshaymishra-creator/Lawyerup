import datetime, json, re, anthropic

DOMAINS = ["sci.gov.in", "delhihighcourt.nic.in", "pib.gov.in"]
today = datetime.date.today()

prompt = f"""Today is {today}. Search for Indian judgments and legal notifications from the last 7 days,
mainly criminal, civil and family law. Pick at most 3. Use only what the source says; never guess a
citation or holding. Do not name parties in family, juvenile or sexual offence matters.
Reply with only a JSON array; each item has: title, case_name, court, date (YYYY-MM-DD),
summary (under 60 words, your own words), url. Use [] if nothing is reliable."""

client = anthropic.Anthropic()
messages = [{"role": "user", "content": prompt}]
found, text = set(), ""
for _ in range(4):
    r = client.messages.create(
        model="claude-sonnet-5-6", max_tokens=8000, messages=messages,
        tools=[{"type": "web_search_20250305", "name": "web_search",
                "max_uses": 6, "allowed_domains": DOMAINS}])
    for b in r.content:
        if b.type == "web_search_tool_result" and isinstance(b.content, list):
            found.update(x.url for x in b.content)
        if b.type == "text":
            text += b.text
    if r.stop_reason != "pause_turn":
        break
    messages.append({"role": "assistant", "content": r.content})

match = re.search(r"\[\s*(\{.*\})?\s*\]", text, re.S)
new = json.loads(match.group(0)) if match else []
old = json.load(open("news.json", encoding="utf-8"))
seen = {n["url"] for n in old}
# keep only links that really came up in the search
new = [n for n in new if n.get("url") in found and n["url"] not in seen]
if new:
    json.dump((new + old)[:30], open("news.json", "w", encoding="utf-8"), indent=2, ensure_ascii=False)
print(len(new), "new items")
