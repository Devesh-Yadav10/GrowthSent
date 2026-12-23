"""Apply one checked, caller-authorized widget patch to a DISPOSABLE OmniProcure staging copy."""
import argparse, asyncio, json, os, sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("repo",type=Path)
    ap.add_argument("project_id")
    ap.add_argument("--write-patch",type=Path)
    ap.add_argument("--apply-reviewed",metavar="FINGERPRINT",help="Without this, only preview the exact diff. Requires GROWTHSENT_INSTALL_GRANT_FILE or GROWTHSENT_INSTALL_GRANT.")
    ap.add_argument("--mode",choices=["overlay","overlay_and_page"],required=True,help="Explicit founder choice for this disposable staging install.")
    args=ap.parse_args()
    root=Path(__file__).resolve().parents[1]; repo=args.repo.resolve()
    service="http://127.0.0.1:8011/p/"+args.project_id
    server=StdioServerParameters(command=sys.executable,cwd=root,env={k:os.environ[k] for k in ("GROWTHSENT_INSTALL_GRANT_FILE","GROWTHSENT_INSTALL_GRANT","PYTHONPATH") if k in os.environ},args=["-m","growthsent_mcp","--repo",str(repo),"--app-origin","http://127.0.0.1:3000","--service-origin",service,"mcp","--allow-apply"])
    async with stdio_client(server) as streams:
        async with ClientSession(*streams) as s:
            await s.initialize()
            async def call(name, args=None):
                response=await s.call_tool(name,args or {})
                if response.isError: raise RuntimeError(response.content)
                return response.structuredContent if response.structuredContent is not None else json.loads(response.content[0].text)
            await call("scan_project"); choices=await call("plan_widget_install")
            if choices["status"]!="choice_required": raise RuntimeError("Expected explicit presentation choice")
            plan=await call("plan_widget_install",{"mode":args.mode})
            if not plan["changed"]:
                print("Already installed; nothing changed.");return
            diff=plan["diff"]
            changes=[line for line in diff.splitlines() if line.startswith(('+','-')) and not line.startswith(('+++','---'))]
            additions=[line for line in changes if line.startswith('+')]
            if not (diff.startswith('--- a/app/layout.tsx\n+++ b/app/layout.tsx\n') and len(changes)<=2 and
                    len(additions)==1 and all('data-growthsent' in line and service+'/embed.js' in line for line in changes)):
                raise RuntimeError("Not the expected one-line, project-scoped root layout change; refused.")
            if args.write_patch: args.write_patch.write_text(diff)
            if args.apply_reviewed is None:
                print(diff); print("Review and approve mode",args.mode,"and fingerprint",plan["fingerprint"],"in your signed-in dashboard.");return
            if args.apply_reviewed!=plan["fingerprint"]: raise RuntimeError("Plan changed; review the new diff before approval.")
            await call("apply_widget_install",{"expected_fingerprint":plan["fingerprint"],"mode":args.mode,"confirmed":True})
            if (await call("plan_widget_install",{"mode":args.mode}))["changed"]: raise RuntimeError("not idempotent")
            print(f"Verified stdio MCP: scan → plan → apply → no-change replan. File: app/layout.tsx. Spaces: {plan['spaces']}")
if __name__=="__main__": asyncio.run(main())
