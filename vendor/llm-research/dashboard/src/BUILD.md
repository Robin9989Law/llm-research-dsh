# Dashboard Frontend Reproducible Build

Single-line reproducible build in `/tmp/llm_research_mcp_ui_build` (keeps `node_modules/` completely outside this repository):

```bash
rm -rf /tmp/llm_research_mcp_ui_build && mkdir -p /tmp/llm_research_mcp_ui_build dashboard/assets && cp dashboard/src/index.html dashboard/src/main.ts /tmp/llm_research_mcp_ui_build/ && (cd /tmp/llm_research_mcp_ui_build && npm init -y >/dev/null && npm install --no-audit --no-fund @modelcontextprotocol/ext-apps@2.0.4 esbuild@0.28.2 >/dev/null && ./node_modules/.bin/esbuild main.ts --bundle --minify --charset=utf8 --format=iife --outfile=bundle.js) && node -e 'const fs=require("fs");const h=fs.readFileSync("dashboard/src/index.html","utf8");const j=fs.readFileSync("/tmp/llm_research_mcp_ui_build/bundle.js","utf8");fs.writeFileSync("dashboard/assets/dashboard.html",h.replace("<!-- INLINE_SCRIPT -->",()=>"<script>"+j.replace(/<\/script/gi,"<\\/script")+"</script>"));' && rm -rf /tmp/llm_research_mcp_ui_build
```

Expected bundled output size (`dashboard/assets/dashboard.html`): `~593 KB` (measured `592,779` bytes), well within the `< 750 KB` (`750 * 1024` bytes) static safety ceiling enforced by `tests/test_dashboard_mcp.py`.
