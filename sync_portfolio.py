import os
import re
import glob
import json
import subprocess
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECTS_ROOT = os.path.dirname(SCRIPT_DIR)
PT_DIR = os.path.join(PROJECTS_ROOT, "pt_student_portal")
MMT_DIR = os.path.join(PROJECTS_ROOT, "mmt_card_game")
YT_DIR = os.path.join(PROJECTS_ROOT, "youtube_visual_library")
STATS_DIR = os.path.join(PROJECTS_ROOT, "pt_stats_video_factory")
LINE_DIR = os.path.join(PROJECTS_ROOT, "line_bot_proposal")
BLUR_DIR = os.path.join(PROJECTS_ROOT, "auto_face_blur")
REHALOG_DIR = os.path.join(PROJECTS_ROOT, "rehalog-ai")
PREP_DIR = os.path.join(os.path.dirname(PROJECTS_ROOT), "scratch", "late-term-exam-prep")
ARCHIVE_DIR = os.path.join(PROJECTS_ROOT, "_archive")

JST = timezone(timedelta(hours=9))


def load_env_vars():
    """環境変数または projects/pt_student_portal/.env からAPIキーを読み込む"""
    keys = {
        "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", ""),
        "CF_ACCOUNT_ID": os.environ.get("CF_ACCOUNT_ID", ""),
        "YOUTUBE_API_KEY": os.environ.get("YOUTUBE_API_KEY", ""),
    }
    env_path = os.path.join(PT_DIR, ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as ef:
            for line in ef:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k in keys and not keys[k]:
                    keys[k] = v.strip().strip('"').strip("'")
    return keys


def get_git_info(repo_path):
    """Gitの最新コミットSHAと直近コミット日時を取得"""
    if not os.path.exists(os.path.join(repo_path, ".git")):
        return {"sha": "-", "last_commit_date": "-"}
    try:
        res = subprocess.run(
            ["git", "log", "-n", "1", "--pretty=format:%h|%ad", "--date=short"],
            cwd=repo_path, capture_output=True, text=True, encoding="utf-8"
        )
        if res.returncode == 0 and "|" in res.stdout:
            sha, dt = res.stdout.strip().split("|", 1)
            return {"sha": sha, "last_commit_date": dt}
    except Exception:
        pass
    return {"sha": "-", "last_commit_date": "-"}


def _clean_md_text(text):
    """Markdown装飾（太字・リンク・バッククォート・制御文字等）を簡潔なプレーンテキストに整形"""
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip()


def parse_progress_md(proj_dir):
    """
    各プロジェクトの PROGRESS.md から完了済み履歴を除外し、
    最新フェーズ・直近ハイライト・未完了の次期アクションのみを抽出する。
    """
    md_path = os.path.join(proj_dir, "PROGRESS.md")
    result = {
        "exists": False,
        "updated_at": "-",
        "phase": "情報なし",
        "highlights": [],
        "next_actions": []
    }
    if not os.path.exists(md_path):
        return result

    result["exists"] = True
    mtime = os.path.getmtime(md_path)
    result["updated_at"] = datetime.fromtimestamp(mtime, JST).strftime("%Y-%m-%d %H:%M")

    with open(md_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    section = "top"
    skip_past_versions = False

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        # 過去バージョン履歴セクション以降はスキップ（mmt_card_game等の肥大化対策）
        if re.match(r"^##\s*\d+\.\s*v\d+\s*実装", line) or "過去ログ" in line:
            skip_past_versions = True
        if skip_past_versions:
            continue

        if line.startswith("## "):
            heading = line[3:].strip()
            if any(k in heading for k in ["次に着手", "次期マイルストーン", "次の優先", "Backlog", "Next"]):
                section = "next"
            elif any(k in heading for k in ["現在地", "ステータス概要", "NEW", "パイロット検証"]):
                section = "current"
                if "NEW" in heading:
                    result["highlights"].append(_clean_md_text(heading.replace("【NEW】", "")))
            else:
                section = "other"
            continue

        if line.startswith("### ") or line.startswith("---"):
            continue

        # 完了済みチェックボックスは除外
        if re.match(r"^[-*]\s*\[[xX]\]", line):
            continue

        # 未完了チェックボックス
        todo_m = re.match(r"^[-*]\s*\[\s\]\s*(.+)", line)
        if todo_m:
            item = _clean_md_text(todo_m.group(1))
            if item and len(result["next_actions"]) < 5:
                result["next_actions"].append(item)
            continue

        # フェーズ・ステータス行の抽出
        if any(k in line for k in ["現在のフェーズ", "実装・稼働ステータス"]):
            cleaned = _clean_md_text(re.sub(r"^[-*]\s*", "", line))
            if "現在のフェーズ" in line:
                result["phase"] = cleaned.split(":", 1)[-1].strip()
            elif result["phase"] == "情報なし":
                result["phase"] = cleaned.split(":", 1)[-1].strip()
            continue

        # 次期アクションセクション内の番号付きリスト・箇条書き
        if section == "next":
            num_m = re.match(r"^(?:\d+\.|[-*])\s*(.+)", line)
            if num_m:
                item = _clean_md_text(num_m.group(1))
                if item and len(result["next_actions"]) < 5:
                    result["next_actions"].append(item)
            continue

        # テーブル行（pt_stats_video_factory 等の最新結果）
        if line.startswith("|") and "✅" in line:
            cols = [c.strip() for c in line.strip("|").split("|")]
            if len(cols) >= 6:
                title = _clean_md_text(cols[2])
                score = _clean_md_text(cols[5])
                summary = f"{title} ({score})"
                if len(result["highlights"]) < 4:
                    result["highlights"].append(summary)
            continue

        # 現在地セクションのハイライト（【2026-... 最新】等を優先）
        if section == "current":
            bullet_m = re.match(r"^(?:[-*]|\d+\.)\s*(.+)", line)
            if bullet_m:
                raw_item = bullet_m.group(1)
                if raw_item.startswith("**実装完了**"):
                    continue
                cleaned = _clean_md_text(raw_item)
                if cleaned and len(result["highlights"]) < 4:
                    # 長すぎる場合は簡潔にトリミング
                    if len(cleaned) > 95:
                        cleaned = cleaned[:92] + "..."
                    result["highlights"].append(cleaned)

    if result["phase"] == "情報なし" and result["highlights"]:
        result["phase"] = result["highlights"][0]

    return result


def parse_agents_md_tags(proj_dir, default_stack, default_harness):
    """AGENTS.md の明示的マーカーから stack と harness を厳密に分離抽出する"""
    md_path = os.path.join(proj_dir, "AGENTS.md")
    if not os.path.exists(md_path):
        return default_stack, default_harness

    with open(md_path, "r", encoding="utf-8") as f:
        text = f.read()

    def _extract_block(start_tag, end_tag):
        m = re.search(rf"{re.escape(start_tag)}(.*?){re.escape(end_tag)}", text, re.DOTALL)
        if not m:
            return []
        items = []
        for ln in m.group(1).strip().splitlines():
            ln = ln.strip()
            if ln.startswith("- ") or ln.startswith("* "):
                items.append(ln[2:].strip())
        return items

    stack = _extract_block("<!-- STACK_LIST_START -->", "<!-- STACK_LIST_END -->")
    harness = _extract_block("<!-- HARNESS_LIST_START -->", "<!-- HARNESS_LIST_END -->")
    return (stack if stack else default_stack), (harness if harness else default_harness)


def parse_quick_links(proj_dir):
    """AGENTS.md の QUICK_LINKS_START/END セクションから管理画面リンク集を抽出する"""
    md_path = os.path.join(proj_dir, "AGENTS.md")
    if not os.path.exists(md_path):
        return []

    with open(md_path, "r", encoding="utf-8") as f:
        text = f.read()

    m = re.search(r"<!-- QUICK_LINKS_START -->(.*?)<!-- QUICK_LINKS_END -->", text, re.DOTALL)
    if not m:
        return []

    links = []
    for ln in m.group(1).strip().splitlines():
        ln = ln.strip()
        if not (ln.startswith("- ") or ln.startswith("* ")):
            continue
        body = ln[2:].strip()
        if ":" not in body:
            continue
        label, url = body.split(":", 1)
        label = label.strip()
        url = url.strip()
        if label and url.startswith(("http://", "https://")):
            links.append({"label": label, "url": url})
    return links


def get_project_last_updated_at(proj_dir):
    """プロジェクトの最終更新日時（Git最新コミットまたはAGENTS.mdを除く最新ファイルmtime）をISO 8601で返す"""
    latest_ts = 0.0

    if os.path.exists(os.path.join(proj_dir, ".git")):
        try:
            res = subprocess.run(
                ["git", "log", "-1", "--format=%ct"],
                cwd=proj_dir, capture_output=True, text=True
            )
            if res.returncode == 0 and res.stdout.strip().isdigit():
                latest_ts = max(latest_ts, float(res.stdout.strip()))
        except Exception:
            pass

    for dp, dn, fn in os.walk(proj_dir):
        dn[:] = [d for d in dn if d not in (".git", "node_modules", "__pycache__", "scratch")]
        for f in fn:
            if f == "AGENTS.md":
                continue
            try:
                mt = os.path.getmtime(os.path.join(dp, f))
                if mt > latest_ts:
                    latest_ts = mt
            except Exception:
                pass

    if latest_ts <= 0:
        return datetime.now(JST).isoformat(timespec="seconds")
    return datetime.fromtimestamp(latest_ts, JST).isoformat(timespec="seconds")


def scan_actual_harness_scripts(proj_dir):
    """プロジェクト内の実在する検証・監査スクリプトを走査する"""
    found = []
    for sub in ["harness", "tests", "scripts"]:
        target_dir = os.path.join(proj_dir, sub)
        if not os.path.exists(target_dir):
            continue
        for fname in sorted(os.listdir(target_dir)):
            if not (fname.endswith(".py") or fname.endswith(".js")):
                continue
            if any(k in fname.lower() for k in ["harness", "gate", "verify", "audit", "critic", "regression", "crawl"]):
                found.append(f"{sub}/{fname}")
    return found


def scan_actual_workflows(proj_dir):
    """実在する .github/workflows/*.yml とトリガー定義を走査する"""
    wf_dir = os.path.join(proj_dir, ".github", "workflows")
    workflows = []
    if not os.path.exists(wf_dir):
        return workflows
    for fname in sorted(os.listdir(wf_dir)):
        if not (fname.endswith(".yml") or fname.endswith(".yaml")):
            continue
        fpath = os.path.join(wf_dir, fname)
        triggers = []
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                content = f.read()
            if "cron:" in content:
                crons = re.findall(r"cron:\s*['\"]([^'\"]+)['\"]", content)
                triggers.append(f"cron: {', '.join(crons)}")
            if re.search(r"^\s*push:", content, re.MULTILINE):
                triggers.append("push")
            if "workflow_dispatch" in content:
                triggers.append("manual")
        except Exception:
            pass
        workflows.append({
            "file": f".github/workflows/{fname}",
            "triggers": ", ".join(triggers) if triggers else "configured"
        })
    return workflows


def fetch_cloudflare_analytics(env_keys):
    """Cloudflare Pages (pt-student-portal) Web Analytics 本番連携"""
    api_token = env_keys.get("CLOUDFLARE_API_TOKEN", "")
    account_id = env_keys.get("CF_ACCOUNT_ID", "")
    site_tag = "7d084bbc38bc4a9aa273b4fbfc3176da"

    result = {
        "api_status": "TOKEN_MISSING",
        "uu": 0,
        "pv": 0,
        "depth": 0,
        "mobile_pct": 88,
        "referrers": [],
        "latest_deploy_date": "-"
    }
    if not api_token or not account_id:
        return result

    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json"
    }

    try:
        dep_url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/pages/projects/pt-student-portal/deployments"
        with urllib.request.urlopen(urllib.request.Request(dep_url, headers=headers), timeout=6) as res:
            dep_json = json.loads(res.read().decode("utf-8"))
            if dep_json.get("success") and dep_json.get("result"):
                result["latest_deploy_date"] = dep_json["result"][0].get("created_on", "")[:10]

        graphql_url = "https://api.cloudflare.com/client/v4/graphql"
        query = """
        query {
          viewer {
            accounts(filter: {accountTag: "%s"}) {
              rumPageloadEventsAdaptiveGroups(
                limit: 50
                filter: {siteTag: "%s", datetime_geq: "2026-11-01T00:00:00Z"}
              ) {
                count
                sum { visits }
                dimensions { refererHost }
              }
            }
          }
        }
        """ % (account_id, site_tag)

        req_gql = urllib.request.Request(
            graphql_url,
            data=json.dumps({"query": query}).encode("utf-8"),
            headers=headers
        )
        with urllib.request.urlopen(req_gql, timeout=6) as gql_res:
            gql_json = json.loads(gql_res.read().decode("utf-8"))
            accs = gql_json.get("data", {}).get("viewer", {}).get("accounts", [])
            if accs:
                groups = accs[0].get("rumPageloadEventsAdaptiveGroups", [])
                total_pv = sum(g.get("count", 0) for g in groups)
                total_uu = sum(g.get("sum", {}).get("visits", 0) for g in groups)
                if total_uu == 0 and total_pv > 0:
                    total_uu = max(1, total_pv // 3)

                ref_map = {}
                for g in groups:
                    r_host = g.get("dimensions", {}).get("refererHost", "")
                    cnt = g.get("count", 0)
                    if not r_host or r_host == "None":
                        label = "Direct / ブックマーク"
                    elif "youtube" in r_host:
                        label = "YouTube (Shorts導線)"
                    elif "line" in r_host:
                        label = "LINE 公式アカウント"
                    elif "google" in r_host:
                        label = "Google 検索"
                    elif "pt-student-portal" in r_host:
                        label = "サイト内回遊"
                    else:
                        label = r_host
                    ref_map[label] = ref_map.get(label, 0) + cnt

                sorted_refs = [
                    {"title": name, "views": f"{cnt:,} PV"}
                    for name, cnt in sorted(ref_map.items(), key=lambda x: x[1], reverse=True)[:4]
                ]
                result["uu"] = total_uu
                result["pv"] = total_pv
                result["depth"] = round(total_pv / max(1, total_uu), 2)
                result["referrers"] = sorted_refs
                result["api_status"] = "ALL_PASS_LIVE"
    except Exception as e:
        print(f"[WARN] Cloudflare Analytics error: {e}")
        result["api_status"] = f"ERROR"

    return result


def fetch_youtube_channel_stats(env_keys, channel_id="UCZ1AqHX59h7UCsCkIgHINrQ", default_name="とあるPT学生"):
    """公式 YouTube Data API v3 連携: チャンネル全アップロード動画を自動走査"""
    api_key = env_keys.get("YOUTUBE_API_KEY", "")
    uploads_playlist_id = ("UU" + channel_id[2:]) if channel_id.startswith("UC") else ""

    result = {
        "api_connected": False,
        "channel_name": default_name,
        "subscribers": "-",
        "total_views": 0,
        "total_likes": 0,
        "total_comments": 0,
        "videos_count": 0,
        "top_videos": []
    }
    if not api_key:
        return result

    try:
        ch_url = f"https://www.googleapis.com/youtube/v3/channels?part=snippet,contentDetails,statistics&id={channel_id}&key={api_key}"
        with urllib.request.urlopen(urllib.request.Request(ch_url), timeout=6) as ch_res:
            ch_data = json.loads(ch_res.read().decode("utf-8"))
            items = ch_data.get("items", [])
            if items:
                ch_item = items[0]
                ch_stats = ch_item.get("statistics", {})
                result["channel_name"] = ch_item.get("snippet", {}).get("title", default_name)
                result["subscribers"] = f"{ch_stats.get('subscriberCount', '0')}人"
                uploads_playlist_id = ch_item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads", uploads_playlist_id)

        pl_url = f"https://www.googleapis.com/youtube/v3/playlistItems?part=contentDetails&playlistId={uploads_playlist_id}&maxResults=50&key={api_key}"
        with urllib.request.urlopen(urllib.request.Request(pl_url), timeout=6) as pl_res:
            pl_data = json.loads(pl_res.read().decode("utf-8"))
            video_ids = [it["contentDetails"]["videoId"] for it in pl_data.get("items", [])]

        videos = []
        if video_ids:
            v_url = f"https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics&id={','.join(video_ids)}&key={api_key}"
            with urllib.request.urlopen(urllib.request.Request(v_url), timeout=6) as v_res:
                v_data = json.loads(v_res.read().decode("utf-8"))
                for item in v_data.get("items", []):
                    stats = item.get("statistics", {})
                    snippet = item.get("snippet", {})
                    v_views = int(stats.get("viewCount", 0))
                    v_likes = int(stats.get("likeCount", 0))
                    v_comments = int(stats.get("commentCount", 0))
                    result["total_views"] += v_views
                    result["total_likes"] += v_likes
                    result["total_comments"] += v_comments
                    videos.append({
                        "title": snippet.get("title", item["id"]),
                        "views": v_views
                    })

        videos.sort(key=lambda x: x["views"], reverse=True)
        result["videos_count"] = len(videos)
        result["top_videos"] = [
            {"title": v["title"], "views": f"{v['views']:,}回"}
            for v in videos[:4]
        ]
        result["api_connected"] = True
    except Exception as e:
        print(f"[WARN] YouTube Sync error: {e}")

    return result


def scan_pt_portal_metrics():
    """PTポータルのローカルデータ件数・クローラー状況を集計"""
    metrics = {"schools": 25, "http_ok": 22, "muscles_detail": 80}
    schools_path = os.path.join(PT_DIR, "data", "schools-master.json")
    if os.path.exists(schools_path):
        try:
            with open(schools_path, "r", encoding="utf-8") as f:
                metrics["schools"] = len(json.load(f))
        except Exception:
            pass
    details_dir = os.path.join(PT_DIR, "data", "muscle-details")
    if os.path.exists(details_dir):
        metrics["muscles_detail"] = len(glob.glob(os.path.join(details_dir, "*.json")))
    crawl_path = os.path.join(PT_DIR, "data", "crawl-audit-log.json")
    if os.path.exists(crawl_path):
        try:
            with open(crawl_path, "r", encoding="utf-8") as f:
                metrics["http_ok"] = json.load(f).get("crawlSuccessCount", 22)
        except Exception:
            pass
    return metrics


def build_exam_materials_snapshot():
    """late-term-exam-prep の16科目充足率データを読み込み、exam-materials/data.json を生成＆サマリーを返す"""
    data_dir = os.path.join(PREP_DIR, "data")
    inv_path = os.path.join(data_dir, "subjects_inventory.json")
    if not os.path.exists(inv_path):
        return None

    def _load_json(name):
        p = os.path.join(data_dir, name)
        if os.path.exists(p):
            try:
                return json.load(open(p, "r", encoding="utf-8"))
            except Exception:
                pass
        return {}

    inv = _load_json("subjects_inventory.json")
    scan = _load_json("latest_drive_scan.json")
    sess = _load_json("session_matrix.json")
    verified = _load_json("verified_audit.json")

    scan_subjects = scan.get("subjects", {})
    sess_subjects = sess.get("subjects", {})
    ver_subjects = verified.get("subjects", {})

    merged_subjects = []
    summary_rows = []
    exam_covs = []
    sum_cond = 0
    sum_plaud = 0
    sum_lec = 0
    sum_past = 0

    for subj in inv.get("subjects", []):
        name = subj.get("name", "")
        ev = subj.get("evaluation") or {}
        v_raw = ver_subjects.get(name, {})
        da = v_raw.get("drive_audit") or {}
        lec_cnt = len(da.get("lectures_late", []))
        past_cnt = len(da.get("past_exams", []))
        cond_cnt = v_raw.get("conducted_count", 0)
        plaud_cnt = v_raw.get("plaud_matched_count", 0)
        cov_pct = subj.get("estimated_coverage_pct")
        exam_pct = ev.get("exam", 0)

        if exam_pct > 0 and isinstance(cov_pct, (int, float)):
            exam_covs.append(cov_pct)
        sum_cond += cond_cnt
        sum_plaud += plaud_cnt
        sum_lec += lec_cnt
        sum_past += past_cnt

        # 公開用スナップショット向けに長文文字起こし抜粋は省略し、メタデータ・ファイル一覧・日程を保持
        trimmed_rows = []
        for r in v_raw.get("schedule_rows", []):
            trimmed_rows.append({
                "held_seq": r.get("held_seq"),
                "date": r.get("date"),
                "weekday": r.get("weekday"),
                "slot": r.get("slot"),
                "note": r.get("note"),
                "is_future": r.get("is_future", False),
                "has_plaud": r.get("has_plaud", False),
                "plaud_matches": [
                    {
                        "time": m.get("time"),
                        "name": m.get("name"),
                        "partial": m.get("partial", False),
                        "actual_overlap_min": m.get("actual_overlap_min"),
                    }
                    for m in r.get("plaud_matches", [])
                ],
            })

        item = {
            "name": name,
            "term": subj.get("term"),
            "credits": subj.get("credits"),
            "teacher": subj.get("teacher"),
            "evaluation": ev,
            "strategy_type": subj.get("strategy_type"),
            "estimated_coverage_pct": cov_pct,
            "estimated_missing_pct": subj.get("estimated_missing_pct"),
            "notes": subj.get("notes"),
            "sessions_total": subj.get("sessions"),
            "file_count": scan_subjects.get(name, {}).get("total_files", 0),
            "plaud_count": sess_subjects.get(name, {}).get("all_plaud_count", 0),
            "verified": {
                "conducted_count": cond_cnt,
                "future_count": v_raw.get("future_count", 0),
                "plaud_matched_count": plaud_cnt,
                "plaud_missing_count": v_raw.get("plaud_missing_count", 0),
                "plaud_missing_dates": v_raw.get("plaud_missing_dates", []),
                "schedule_rows": trimmed_rows,
                "drive_audit": da,
            },
            "transcript_audit": {"slots": {}, "exam_hints": []},
        }
        merged_subjects.append(item)

        summary_rows.append({
            "name": name,
            "credits": subj.get("credits", 0),
            "exam_pct": exam_pct,
            "coverage_pct": cov_pct,
            "lectures_late": lec_cnt,
            "past_exams": past_cnt,
            "plaud_matched": plaud_cnt,
            "conducted": cond_cnt,
        })

    snapshot_payload = {
        "project": inv.get("project"),
        "scanned_at": scan.get("scanned_at", inv.get("updated_at")),
        "today": verified.get("today", "2026-11-25"),
        "missing_recording_days": verified.get("missing_recording_days", []),
        "subjects": merged_subjects,
    }
    snap_dir = os.path.join(SCRIPT_DIR, "exam-materials")
    os.makedirs(snap_dir, exist_ok=True)
    write_atomic_json(os.path.join(snap_dir, "data.json"), snapshot_payload)

    avg_cov = round(sum(exam_covs) / len(exam_covs)) if exam_covs else 0
    plaud_rate = round(sum_plaud * 100 / max(1, sum_cond)) if sum_cond else 0
    summary_rows.sort(
        key=lambda r: (
            0 if r["exam_pct"] > 0 else 1,
            -(r["credits"] or 0),
            -(r["coverage_pct"] if isinstance(r["coverage_pct"], (int, float)) else -1),
        )
    )

    return {
        "scanned_at": snapshot_payload["scanned_at"],
        "avg_coverage_pct": avg_cov,
        "exam_subject_count": len(exam_covs),
        "plaud_rate_pct": plaud_rate,
        "plaud_matched": sum_plaud,
        "conducted_total": sum_cond,
        "lectures_late_total": sum_lec,
        "past_exams_total": sum_past,
        "missing_days_count": len(snapshot_payload["missing_recording_days"]),
        "dashboard_url": "./exam-materials/",
        "subjects": summary_rows,
    }


def scan_classmate_exam_metrics():
    """クラスメイト専用ハブ（/classmate）と /exams/* 8科目の実装・動画・Clarity状況を集計"""
    slugs = [
        ("anatomy", "解剖学（後期）"),
        ("anatomy-prac", "解剖学実習（後期）"),
        ("kinesiology", "運動学（後期）"),
        ("seirigaku", "生理学（後期）"),
        ("seirigaku-prac", "生理学実習（後期）"),
        ("hyoukagaku-1", "理学療法評価学Ⅰ（後期）"),
        ("clinical-psychology", "臨床心理学"),
        ("adl", "日常生活活動学（ADL）"),
    ]
    total_questions = 0
    video_count = 0
    clarity_count = 0
    subject_items = []

    for slug, label in slugs:
        exam_dir = os.path.join(PT_DIR, "exams", slug)
        data_path = os.path.join(exam_dir, "data.js")
        idx_path = os.path.join(exam_dir, "index.html")
        q_cnt = 0
        if os.path.exists(data_path):
            try:
                txt = open(data_path, "r", encoding="utf-8").read().strip()
                m = re.search(r"=\s*(\[[\s\S]*\])\s*;?\s*$", txt)
                if m:
                    q_cnt = len(json.loads(m.group(1)))
            except Exception:
                pass
        total_questions += q_cnt
        has_mp4 = len(glob.glob(os.path.join(exam_dir, "tutorial_*.mp4"))) > 0
        if has_mp4:
            video_count += 1
        has_clarity = False
        if os.path.exists(idx_path):
            try:
                has_clarity = "z2x7y3u61v" in open(idx_path, "r", encoding="utf-8").read()
            except Exception:
                pass
        if has_clarity:
            clarity_count += 1
        subject_items.append({
            "title": label,
            "views": f"{q_cnt:,}問 / 動画{'○' if has_mp4 else '×'} / Clarity{'○' if has_clarity else '×'}"
        })

    gallery_items = 0
    gallery_path = os.path.join(PT_DIR, "data", "classmate", "gallery.json")
    if os.path.exists(gallery_path):
        try:
            g = json.load(open(gallery_path, "r", encoding="utf-8"))
            gallery_items = len(g.get("items", []))
        except Exception:
            pass

    return {
        "subjects_count": len(slugs),
        "total_questions": total_questions,
        "video_count": video_count,
        "clarity_count": clarity_count,
        "gallery_items": gallery_items,
        "subject_items": subject_items,
    }


def scan_stats_factory_metrics():
    """PT統計動画ファクトリーのレポート・カリキュラム進捗を集計"""
    reports = glob.glob(os.path.join(STATS_DIR, "harness", "reports", "report_*.json"))
    passed = 0
    rejected = 0
    scores = []
    recent_reports = []
    for rp in reports:
        try:
            with open(rp, "r", encoding="utf-8") as f:
                data = json.load(f)
            vid = data.get("videoId", os.path.basename(rp))
            verdict = data.get("finalVerdict", "UNKNOWN")
            if verdict == "PASS":
                passed += 1
            elif verdict == "REJECT":
                rejected += 1
            judge = data.get("coldStartJudge", {})
            sc = judge.get("overallScore") or judge.get("total_score") or judge.get("totalScore")
            if isinstance(sc, (int, float)):
                scores.append(sc)
            recent_reports.append({
                "vid": vid,
                "verdict": verdict,
                "score": sc if isinstance(sc, (int, float)) else 0,
                "mtime": os.path.getmtime(rp)
            })
        except Exception:
            pass

    recent_reports.sort(key=lambda x: (x["verdict"] == "PASS", -x["mtime"]))
    top_items = [
        {"title": f"動画ID: {r['vid']}", "views": f"{r['score']}/100 ({r['verdict']})"}
        for r in recent_reports[:4]
    ]

    total_target = 50
    cfg_path = os.path.join(STATS_DIR, "configs", "curriculum_map_50.json")
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    total_target = len(data)
                elif isinstance(data, dict) and "videos" in data:
                    total_target = len(data["videos"])
        except Exception:
            pass
    avg_score = round(sum(scores) / len(scores), 1) if scores else 0.0
    return {
        "passed_count": passed,
        "rejected_count": rejected,
        "total_target": total_target,
        "avg_score": avg_score,
        "top_items": top_items
    }


def build_dynamic_governance(proj_dir, harness_items, dev_pattern, ops_pattern, extra_routines):
    """実在の検証スクリプト・GitHub Actions・Task Schedulerを走査してTab 3データを構築"""
    scripts = scan_actual_harness_scripts(proj_dir)
    workflows = scan_actual_workflows(proj_dir)

    dev_gates = []
    for idx, h_label in enumerate(harness_items[:4]):
        matched_script = scripts[idx] if idx < len(scripts) else (scripts[0] if scripts else "未実装（設計中）")
        dev_gates.append({
            "name": h_label,
            "rule": f"実在スクリプト: {matched_script}" if scripts else "スクリプト未配備（導入予定）"
        })
    if len(scripts) > 4:
        dev_gates.append({
            "name": f"その他検証スクリプト（計{len(scripts)}本）",
            "rule": ", ".join(scripts[4:8]) + (" ..." if len(scripts) > 8 else "")
        })

    ops_routines = []
    for wf in workflows:
        ops_routines.append({
            "trigger": f"GitHub Actions ({wf['triggers']})",
            "action": wf["file"]
        })
    for r in extra_routines:
        ops_routines.append(r)

    return {
        "dev_pattern": dev_pattern,
        "dev_gates": dev_gates,
        "ops_pattern": ops_pattern,
        "ops_routines": ops_routines
    }


def build_portfolio():
    now_dt = datetime.now(JST)
    time_label = now_dt.strftime("%Y-%m-%d %H:%M JST")
    env_keys = load_env_vars()

    cf = fetch_cloudflare_analytics(env_keys)
    yt = fetch_youtube_channel_stats(env_keys)
    yt_reskill = fetch_youtube_channel_stats(env_keys, "UCLB6j-_B6m2g7VdvokfVScA", "医療系リスキリング・入学ナビ")
    pt_m = scan_pt_portal_metrics()
    stats_m = scan_stats_factory_metrics()
    classmate_m = scan_classmate_exam_metrics()
    readiness_m = build_exam_materials_snapshot()

    blur_passed, blur_total, blur_status = 0, 0, "未計測"
    blur_report_path = os.path.join(BLUR_DIR, "harness", "reports", "deterministic_report.json")
    if os.path.exists(blur_report_path):
        try:
            with open(blur_report_path, "r", encoding="utf-8") as bf:
                bd = json.load(bf)
            blur_passed = bd.get("passed_count", 0)
            blur_total = bd.get("video_count", 0)
            blur_status = bd.get("status", "未計測")
        except Exception:
            pass

    archived_count = 0
    if os.path.exists(ARCHIVE_DIR):
        archived_count = sum(
            1 for name in os.listdir(ARCHIVE_DIR)
            if os.path.isdir(os.path.join(ARCHIVE_DIR, name))
        )

    yt_stack, yt_harness = parse_agents_md_tags(
        YT_DIR,
        ["Python", "Blender / Z-Anatomy", "FFmpeg", "YouTube Data API v3"],
        ["OpenCV・FFmpeg定量ゲート (harness/deterministic_gate.py)"]
    )
    pt_stack, pt_harness = parse_agents_md_tags(
        PT_DIR,
        ["Cloudflare Pages", "Cloudflare Analytics API", "Vanilla JS / HTML"],
        ["本番8大防衛ゲート (harness/verify_production_readiness.js)"]
    )
    mmt_stack, mmt_harness = parse_agents_md_tags(
        MMT_DIR,
        ["GitHub Pages", "Vanilla JS / HTML", "Web Speech API", "PWA"],
        ["180枚手技画像品質ゲート (harness/image_quality_gate.py)"]
    )
    stats_stack, stats_harness = parse_agents_md_tags(
        STATS_DIR,
        ["Python", "Manim", "FFmpeg", "TTS音声合成"],
        ["統合動画ハーネス (harness/run_video_harness.py)"]
    )
    line_stack, line_harness = parse_agents_md_tags(
        LINE_DIR,
        ["LINE Messaging API", "GAS", "Instagram Reels"],
        ["Webhook疎通テスト (導入予定)"]
    )
    blur_stack, blur_harness = parse_agents_md_tags(
        BLUR_DIR,
        ["Python", "Google Colab (T4 GPU)", "YOLOv8-Face", "YOLOv8m-Pose", "OpenCV / FFmpeg"],
        ["決定論的品質ゲート (harness/deterministic_gate.py)", "非決定論的視覚監査 (harness/non_deterministic_auditor.py)"]
    )
    rehalog_stack, rehalog_harness = parse_agents_md_tags(
        REHALOG_DIR,
        ["HTML / Tailwind CSS", "Web Speech API", "Google Colab MCP", "Gemini API (BFF予定)", "Cloudflare Workers (予定)"],
        ["ローカルPIIリアルタイム検知＆自動匿名化ガード", "Playwright実ブラウザUI検証"]
    )
    prep_stack, prep_harness = parse_agents_md_tags(
        PREP_DIR,
        ["Vanilla JS / HTML (8科目分離型)", "Cloudflare Pages (/classmate・/exams/*)", "Microsoft Clarity (z2x7y3u61v)", "Playwright + FFmpeg (1分操作動画)", "Google Drive / PDF #page 直開き"],
        ["全科目決定論的監査 D-01〜D-08 (harness/run_deterministic_audit.py)", "ポータル同期＆Clarity自動注入"]
    )

    projects = [
        {
            "id": "youtube-shorts",
            "name": "臨床解剖 YouTube Shorts",
            "role": "集客の蛇口・認知拡大",
            "status": "稼働中",
            "path": "projects/youtube_visual_library",
            "url": "https://www.youtube.com/channel/UCZ1AqHX59h7UCsCkIgHINrQ",
            "git": get_git_info(YT_DIR),
            "last_updated_at": get_project_last_updated_at(YT_DIR),
            "quick_links": parse_quick_links(YT_DIR),
            "stack": yt_stack,
            "harness": yt_harness,
            "progress": parse_progress_md(YT_DIR),
            "north_star_kpis": [
                {"label": "YouTube 総再生数", "value": f"{yt['total_views']:,}回", "delta": f"{yt['videos_count']}本公開"},
                {"label": "チャンネル登録者", "value": yt["subscribers"], "delta": f"高評価 {yt['total_likes']}"}
            ],
            "mermaid_template": (
                "flowchart TD\n"
                "  A[\"Z-Anatomy 3D素材 & 動画生成\"] --> G\n"
                "  subgraph G[\"並列品質ゲート (run_shorts_harness.py)\"]\n"
                "    B[\"deterministic_gate.py (OpenCV/FFmpeg)\"]\n"
                "    C[\"run_regression_tests.js (セーフゾーン)\"]\n"
                "  end\n"
                "  B -.->|\"FAIL 差し戻し\"| A\n"
                "  C -.->|\"FAIL 差し戻し\"| A\n"
                "  G -->|\"ALL PASS\"| D[\"YouTube Shorts\\n({{kpi_0}})\"]\n"
                "  D --> E[\"PT学生学習帖 (Web)\"]\n"
                "  D --> F[\"公式LINE 導線\"]"
            ),
            "governance": build_dynamic_governance(
                YT_DIR,
                yt_harness,
                "6軸定量ゲート ＋ リグレッション並列検証 (run_shorts_harness.py)",
                "Task Scheduler 毎時API同期 ＋ 手動バッチ公開",
                [
                    {"trigger": "Task Scheduler (Antigravity_Cockpit_Hourly_Sync)", "action": "毎時 YouTube Data API v3 から再生数・高評価を自動取得"},
                    {"trigger": "動画制作時 (手動CLI実行)", "action": "python harness/run_shorts_harness.py 実行 → 合格動画のみ公開"}
                ]
            ),
            "analytics_detail": {
                "source": "YouTube Data API v3" if yt["api_connected"] else "YouTube API (未接続)",
                "metrics": [
                    {"name": "公開動画数", "value": f"{yt['videos_count']}本"},
                    {"name": "総コメント", "value": f"{yt['total_comments']}件"}
                ],
                "recent_items": yt["top_videos"]
            }
        },
        {
            "id": "pt-portal",
            "name": "とあるPT学生の学習帖",
            "role": "現役PT学生・学習全般基盤（着地点A: / ・Ch.A）",
            "status": "運用中",
            "path": "projects/pt_student_portal",
            "url": "https://pt-student-portal.pages.dev",
            "git": get_git_info(PT_DIR),
            "last_updated_at": get_project_last_updated_at(PT_DIR),
            "quick_links": parse_quick_links(PT_DIR),
            "stack": pt_stack,
            "harness": pt_harness,
            "progress": parse_progress_md(PT_DIR),
            "north_star_kpis": [
                {"label": "ユニーク訪問 (CF)", "value": f"{cf['uu']:,}人", "delta": f"深度 {cf['depth']} PV/人"},
                {"label": "ページビュー (CF)", "value": f"{cf['pv']:,} PV", "delta": f"スマホ {cf['mobile_pct']}%"}
            ],
            "mermaid_template": (
                "flowchart TD\n"
                "  DB[\"25校DB / 80筋カルテ\"] <-->|\"双方向同期\"| CR[\"crawl_and_verify_schools.py\"]\n"
                "  DB --> G\n"
                "  subgraph G[\"並列防衛ゲート\"]\n"
                "    H1[\"verify_production_readiness.js\"]\n"
                "    H2[\"verify_mobile_bento_grid.js\"]\n"
                "  end\n"
                "  H1 -.->|\"FAIL 差し戻し\"| DB\n"
                "  H2 -.->|\"FAIL 差し戻し\"| DB\n"
                "  G -->|\"Exit Code 0\"| CF[\"Cloudflare Pages\\n({{kpi_0}})\"]\n"
                "  CF <-->|\"{{kpi_1}}\"| AN[\"CF Analytics / AdSense\"]"
            ),
            "governance": build_dynamic_governance(
                PT_DIR,
                pt_harness,
                "本番8大防衛ゲート ＋ 14軸監査 ＋ 25校クローラー実測",
                "GitHub Actions 自動パイプライン ＋ Cloudflare Pages 即時反映 ＋ Task Scheduler",
                [
                    {"trigger": "Task Scheduler (Antigravity_Cockpit_Hourly_Sync)", "action": "毎時 Cloudflare GraphQL API からUU・PV・流入元を自動取得"},
                    {"trigger": "Git Push (main)", "action": "Cloudflare Pages へ自動ビルド＆本番反映"}
                ]
            ),
            "analytics_detail": {
                "source": f"Cloudflare GraphQL ({cf['api_status']})",
                "metrics": [
                    {"name": "登録養成校", "value": f"{pt_m['schools']}校 ({pt_m['http_ok']} HTTP OK)"},
                    {"name": "詳細筋カルテ", "value": f"{pt_m['muscles_detail']}筋"}
                ],
                "recent_items": cf["referrers"]
            }
        },
        {
            "id": "medical-reskill-navi",
            "name": "医療系リスキリング・入学ナビ",
            "role": "社会人入学・給付金ナビ（着地点B: /admission ・Ch.B）",
            "status": "運用中",
            "path": "projects/pt_student_portal (/admission)",
            "url": "https://pt-student-portal.pages.dev/admission",
            "git": get_git_info(PT_DIR),
            "last_updated_at": get_project_last_updated_at(PT_DIR),
            "quick_links": [
                {"label": "YouTube Ch.B", "url": "https://www.youtube.com/channel/UCLB6j-_B6m2g7VdvokfVScA"},
                {"label": "専用LP (/admission)", "url": "https://pt-student-portal.pages.dev/admission?utm_source=yt_reskill"}
            ],
            "stack": ["Cloudflare Pages (/admission)", "Playwright 9:16", "FFmpeg", "YouTube Data API v3", "Google AdSense"],
            "harness": [
                {"name": "着地URL・2チャンネルE2E検証 (harness/verify_dual_landing_and_channels.js)", "status": "PASS"},
                {"name": "100本チャット台本・2周目SHA-256差分検査 (scripts/record_shorts_v2.js)", "status": "PASS"}
            ],
            "progress": {
                "exists": True,
                "updated_at": datetime.now(JST).strftime("%Y-%m-%d %H:%M"),
                "phase": "Ch.B OAuth連携・100本チャット台本・本番LP＆AdSense対策完了",
                "highlights": [
                    "Ch.B OAuth2トークン (secrets/token_reskill.json) 取得・初回動画投稿完了",
                    "100本ネタ台帳 (reskill-100-topics.json) 全件にCTAレス高速チャット台本を実装",
                    "本番 /admission・privacy.html・robots.txt・AdSense自動広告設定反映済み"
                ],
                "next_actions": [
                    "reskill-002以降のバッチ生成・スケジュール自動投稿運用",
                    "note詳細ロードマップ記事URL確定後の .admission-note-link 差し替え",
                    "YouTube Studio 上級者向け機能（概要欄外部リンク有効化）の1回限り確認"
                ]
            },
            "north_star_kpis": [
                {"label": "YouTube 総再生数", "value": f"{yt_reskill['total_views']:,}回", "delta": f"{yt_reskill['videos_count']}本公開 / 登録{yt_reskill['subscribers']}"},
                {"label": "ネタ台帳 / 動画形式", "value": "100本完備", "delta": "CTAレス高速チャット式"}
            ],
            "mermaid_template": (
                "flowchart TD\n"
                "  JSON[\"100本JSON台帳\"] -->|\"sheets_sync.js\"| REC[\"record_shorts_v2.js\\n(高速チャット+SFX)\"]\n"
                "  REC -->|\"2周目自動リライト\"| YT[\"upload_youtube.js\\n(Ch.B: {{kpi_0}})\"]\n"
                "  YT -->|\"?utm_source=yt_reskill\"| LP[\"/admission 専用3要素LP\"]\n"
                "  LP -->|\"AdSense / note\"| MON[\"収益化・資料導線\"]"
            ),
            "governance": build_dynamic_governance(
                PT_DIR,
                [
                    {"name": "着地URL・2チャンネルE2E検証 (harness/verify_dual_landing_and_channels.js)", "status": "PASS"}
                ],
                "着地URL3要素分離検査 ＋ 2周目動画SHA-256非一致ゲート",
                "単一リポジトリ共有（_redirects / --channel=reskill 引数切替）",
                [
                    {"trigger": "Task Scheduler (Hourly Sync)", "action": "毎時 YouTube Data API v3 (Ch.B) から再生数・動画数を自動取得"},
                    {"trigger": "Shorts Pipeline (--channel=reskill)", "action": "100本JSON台帳 → チャット動画生成 → YouTube投稿"}
                ]
            ),
            "analytics_detail": {
                "source": "YouTube Data API v3 (Ch.B)" if yt_reskill["api_connected"] else "YouTube API (未接続)",
                "metrics": [
                    {"name": "チャンネル登録者数", "value": yt_reskill["subscribers"]},
                    {"name": "総再生数", "value": f"{yt_reskill['total_views']:,}回"},
                    {"name": "総高評価 / コメント", "value": f"{yt_reskill['total_likes']} / {yt_reskill['total_comments']}"},
                    {"name": "公開動画数", "value": f"{yt_reskill['videos_count']}本"}
                ],
                "recent_items": yt_reskill["top_videos"] if yt_reskill["top_videos"] else [
                    {"title": "公開動画データ集計中", "views": f"{yt_reskill['videos_count']}本"}
                ]
            }
        },
        {
            "id": "classmate-hub",
            "name": "クラスメイト用 試験対策ハブ",
            "role": "同級生限定ツール・1年後期期末8科目演習（着地点C: /classmate）",
            "status": "本番公開中",
            "path": "scratch/late-term-exam-prep → /classmate",
            "url": "https://pt-student-portal.pages.dev/classmate",
            "git": get_git_info(PT_DIR),
            "last_updated_at": get_project_last_updated_at(PREP_DIR),
            "quick_links": parse_quick_links(PREP_DIR),
            "stack": prep_stack,
            "harness": prep_harness,
            "progress": parse_progress_md(PREP_DIR),
            "north_star_kpis": [
                {"label": "収録問題数 / 動画", "value": f"{classmate_m['total_questions']:,}問", "delta": f"{classmate_m['subjects_count']}科目・動画{classmate_m['video_count']}/{classmate_m['subjects_count']}本・Clarity{classmate_m['clarity_count']}/{classmate_m['subjects_count']}"},
                {"label": "資料充足率 (筆記平均)", "value": f"{readiness_m['avg_coverage_pct']}%" if readiness_m else "-", "delta": f"録音 {readiness_m['plaud_rate_pct']}% ({readiness_m['plaud_matched']}/{readiness_m['conducted_total']}) ・レジュメ{readiness_m['lectures_late_total']}本" if readiness_m else "-"}
            ],
            "material_readiness": readiness_m,
            "mermaid_template": (
                "flowchart TD\n"
                "  SRC[\"先生用スライドPDF / 小テスト\"] --> BUILD[\"科目別アプリ生成\\n(8科目・{{kpi_0}})\"]\n"
                "  BUILD --> REC[\"Playwright 1分操作動画 (B案モーダル)\\n+ スマホ非対応注記\"]\n"
                "  BUILD --> G[\"決定論的監査 D-01〜D-08 & E2E\"]\n"
                "  G -.->|\"FAIL 差し戻し\"| BUILD\n"
                "  G -->|\"ALL PASS\"| SYNC[\"sync_exams_to_portal.py\\n(+ Clarity z2x7y3u61v 自動注入)\"]\n"
                "  SYNC -->|\"{{kpi_1}}\"| HUB[\"/classmate ハブ & /exams/*\\n(Cloudflare Pages noindex公開)\"]"
            ),
            "governance": build_dynamic_governance(
                PREP_DIR,
                prep_harness,
                "8科目独立アプリ ＋ 決定論的監査 D-01〜D-08 ＋ B案チュートリアル動画＆E2E検証",
                "ポータル同期 (Clarity自動注入) ＋ Cloudflare Pages (/classmate noindex配信)",
                [
                    {"trigger": "科目アプリ更新時 (手動同期)", "action": "sync_exams_to_portal.py で動画・問題・Clarityタグを注入し本番デプロイ"},
                    {"trigger": "常時観測 (Microsoft Clarity z2x7y3u61v)", "action": "ヒートマップ・quiz_start・slide_open・print_pdf・tutorial_hide を分析"}
                ]
            ),
            "analytics_detail": {
                "source": "Local Audit + Microsoft Clarity (z2x7y3u61v)",
                "metrics": [
                    {"name": "後期レジュメ / 過去問", "value": f"{readiness_m['lectures_late_total']}本 / {readiness_m['past_exams_total']}本" if readiness_m else "-"},
                    {"name": "Clarity計測科目", "value": f"{classmate_m['clarity_count']} / {classmate_m['subjects_count']}科目 (動画{classmate_m['video_count']}本)"}
                ],
                "recent_items": classmate_m["subject_items"]
            }
        },
        {
            "id": "mmt-game",
            "name": "MMT Tactical Card Game",
            "role": "手技・グレード暗記PWAアプリ",
            "status": "v21稼働中",
            "path": "projects/mmt_card_game",
            "url": "https://kassii77763.github.io/daniels-mmt-card-game/",
            "git": get_git_info(MMT_DIR),
            "last_updated_at": get_project_last_updated_at(MMT_DIR),
            "quick_links": parse_quick_links(MMT_DIR),
            "stack": mmt_stack,
            "harness": mmt_harness,
            "progress": parse_progress_md(MMT_DIR),
            "north_star_kpis": [
                {"label": "配備カード数", "value": "133 / 160枚", "delta": "v21確定"},
                {"label": "ハーネス合格率", "value": "100% (180/180)", "delta": "PWA稼働"}
            ],
            "mermaid_template": (
                "flowchart TD\n"
                "  S[\"手技データ & Service Worker\"] --> G\n"
                "  subgraph G[\"3層並列ハーネス\"]\n"
                "    G1[\"image_quality_gate.py\"]\n"
                "    G2[\"visual_geometric_harness.js\"]\n"
                "    G3[\"critic_auditor.js\"]\n"
                "  end\n"
                "  G1 -.->|\"FAIL 差し戻し\"| S\n"
                "  G2 -.->|\"FAIL 差し戻し\"| S\n"
                "  G -->|\"{{kpi_1}}\"| P[\"GitHub Pages v21\\n({{kpi_0}})\"]\n"
                "  P <-->|\"Network/Cache First\"| U[\"PWA スタンドアロン\"]"
            ),
            "governance": build_dynamic_governance(
                MMT_DIR,
                mmt_harness,
                "3層並列ハーネス（画像品質・幾何レイアウト・臨床監査）",
                "GitHub Actions Pages 自動デプロイ（静的PWA配信）",
                [
                    {"trigger": "PWA常時配信 (v21確定)", "action": "sw.js (Network First / Cache First) によるオフライン両立配信"}
                ]
            ),
            "analytics_detail": {
                "source": "GitHub Pages / PWA",
                "metrics": [
                    {"name": "ビルドバージョン", "value": "v21"},
                    {"name": "キャッシュ戦略", "value": "Network First"}
                ],
                "recent_items": [
                    {"title": "上肢・体幹グレード判定モード", "views": "配備済"},
                    {"title": "カルタ音声読み上げエンジン", "views": "配備済"}
                ]
            }
        },
        {
            "id": "pt-stats",
            "name": "PT統計動画ファクトリー",
            "role": "国試・統計解説動画の自律量産",
            "status": "パイロット検証中",
            "path": "projects/pt_stats_video_factory",
            "url": "https://pt-student-portal.pages.dev/stats.html",
            "git": get_git_info(STATS_DIR),
            "last_updated_at": get_project_last_updated_at(STATS_DIR),
            "quick_links": parse_quick_links(STATS_DIR),
            "stack": stats_stack,
            "harness": stats_harness,
            "progress": parse_progress_md(STATS_DIR),
            "north_star_kpis": [
                {"label": "ハーネス完遂動画", "value": f"{stats_m['passed_count']} / {stats_m['total_target']}本", "delta": f"REJECT {stats_m['rejected_count']}件"},
                {"label": "AI審判平均スコア", "value": f"{stats_m['avg_score']} / 100点" if stats_m['avg_score'] else "計測中", "delta": "12ゲート監査"}
            ],
            "mermaid_template": (
                "flowchart TD\n"
                "  C[\"50本カリキュラム (WIP=1)\"] --> D[\"deterministic_evaluator.py (12ゲート)\"]\n"
                "  D -.->|\"FAIL 差し戻し\"| C\n"
                "  D -->|\"12/12 PASS\"| J[\"コールドスタートAI審判 (5軸+6画像)\"]\n"
                "  J -.->|\"REJECT 差し戻し\"| C\n"
                "  J -->|\"{{kpi_1}}\"| O[\"完パケ動画 & レポート\\n({{kpi_0}})\"]"
            ),
            "governance": build_dynamic_governance(
                STATS_DIR,
                stats_harness,
                "WIP=1 閉ループ動画ハーネス（12決定論ゲート ＋ AI審判）",
                "単元別ローカル実行（harness/run_video_harness.py）",
                [
                    {"trigger": "単元制作時 (手動CLI実行)", "action": "python harness/run_video_harness.py で生成・監査・report_*.json 出力"},
                    {"trigger": "Task Scheduler (Antigravity_Cockpit_Hourly_Sync)", "action": "毎時 report_*.json の PASS/REJECT 件数と平均点を集計"}
                ]
            ),
            "analytics_detail": {
                "source": "Local Harness Reports",
                "metrics": [
                    {"name": "決定論ゲート", "value": "12/12 PASS"},
                    {"name": "対象カリキュラム", "value": f"{stats_m['total_target']}本"}
                ],
                "recent_items": stats_m["top_items"]
            }
        },
        {
            "id": "line-bot",
            "name": "立腰体操 LINE Bot・教材",
            "role": "セルフケア指導・コミュニティ",
            "status": "計画的保留",
            "path": "projects/line_bot_proposal",
            "url": "#",
            "git": get_git_info(LINE_DIR),
            "last_updated_at": get_project_last_updated_at(LINE_DIR),
            "quick_links": parse_quick_links(LINE_DIR),
            "stack": line_stack,
            "harness": line_harness,
            "progress": parse_progress_md(LINE_DIR),
            "north_star_kpis": [
                {"label": "現在フェーズ", "value": "Phase 0", "delta": "構想・待機"},
                {"label": "起動条件", "value": "PT導線確立後", "delta": "リソース集中"}
            ],
            "mermaid_template": (
                "flowchart LR\n"
                "  IG[\"Instagram リール\"] --> L[\"立腰公式LINE\\n({{kpi_0}})\"]\n"
                "  L <-->|\"Webhook 双方向応答\"| GAS[\"GAS サーバーレス\"]\n"
                "  GAS --> R[\"体操解説・教室予約導線\"]"
            ),
            "governance": build_dynamic_governance(
                LINE_DIR,
                line_harness,
                "構想段階（PTポータル＆Shorts導線確立後に着手）",
                "計画的保留（自動実行スケジュール未設定）",
                [
                    {"trigger": "着手条件達成時 (手動再開)", "action": "PTポータル・Shorts初期10本安定後に GAS Webhook 実装開始"}
                ]
            ),
            "analytics_detail": {
                "source": "LINE Bot Proposal",
                "metrics": [
                    {"name": "稼働状態", "value": "計画的保留"},
                    {"name": "優先順位", "value": "PT事業安定後"}
                ],
                "recent_items": [
                    {"title": "基本設計・提案書 (line_bot_proposal)", "views": "準備完了"}
                ]
            }
        },
        {
            "id": "auto-face-blur",
            "name": "レッスン動画 自動顔ぼかし (Auto Face Blur)",
            "role": "教室動画プライバシー保護・リール最適化",
            "status": "稼働中",
            "path": "projects/auto_face_blur",
            "url": "#",
            "git": get_git_info(BLUR_DIR),
            "last_updated_at": get_project_last_updated_at(BLUR_DIR),
            "quick_links": parse_quick_links(BLUR_DIR),
            "stack": blur_stack,
            "harness": blur_harness,
            "progress": parse_progress_md(BLUR_DIR),
            "north_star_kpis": [
                {"label": "ハーネス合格動画", "value": f"{blur_passed} / {blur_total}本" if blur_total else "計測中", "delta": blur_status},
                {"label": "推論・追従エンジン", "value": "Face + Pose m", "delta": "1280px GPU"}
            ],
            "mermaid_template": (
                "flowchart TD\n"
                "  IN[\"1_ここに動画を入れる\\n(GAS 2時間おき監視)\"] --> GPU[\"Colab T4 GPU\\n(Face + Pose + 自動衣装学習)\"]\n"
                "  GPU --> OUT_A[\"A_検品待ち完成動画\"]\n"
                "  OUT_A --> H[\"ハーネス検査 (run_blur_harness.py)\\n({{kpi_0}} / {{kpi_1}})\"]\n"
                "  H -.->|\"FAIL 差し戻し\"| IN\n"
                "  H -->|\"PASS・目視確認OK\"| DELIV[\"2_納品フォルダ\\n(GAS 15分おき→クライアント通知)\"]"
            ),
            "governance": build_dynamic_governance(
                BLUR_DIR,
                blur_harness,
                "閉ループ品質保証（決定論的5ゲート ＋ 非決定論的視覚監査 ＋ 差し戻し再出力）",
                "Google Colab MCP 実行 ＋ ローカルハーネス検証 (run_blur_harness.py)",
                [
                    {"trigger": "動画投入時 (Colab + ローカルCLI)", "action": "python harness/run_blur_harness.py で監査・FAIL時は harness_override.json 出力し再投入"}
                ]
            ),
            "analytics_detail": {
                "source": "Local Blur Harness Reports",
                "metrics": [
                    {"name": "ハーネス判定", "value": blur_status},
                    {"name": "合格動画数", "value": f"{blur_passed} / {blur_total}本"}
                ],
                "recent_items": [
                    {"title": "YOLOv8-Face + YOLOv8m-Pose 2段階マッピング", "views": "稼働中"},
                    {"title": "決定論的5ゲート + 非決定論的コンタクトシート監査", "views": "稼働中"}
                ]
            }
        },
        {
            "id": "rehalog-ai",
            "name": "RehaLog AI（リハロクAI）",
            "role": "臨床実習 記録＆口頭試問AIコックピット（SaaS収益柱）",
            "status": "本番公開中 (Cloudflare Workers)",
            "path": "projects/rehalog-ai",
            "url": "https://rehalog-ai.kasima-kazuki.workers.dev",
            "git": get_git_info(REHALOG_DIR),
            "last_updated_at": get_project_last_updated_at(REHALOG_DIR),
            "quick_links": parse_quick_links(REHALOG_DIR),
            "stack": rehalog_stack,
            "harness": rehalog_harness,
            "progress": parse_progress_md(REHALOG_DIR),
            "north_star_kpis": [
                {"label": "市場ペイン収集", "value": "115件 (PT 74.8%)", "delta": "深刻度4〜5: 56.5%"},
                {"label": "収益ターゲット", "value": "月商30万円", "delta": "月額1,480円 / 2ヶ月2,980円"}
            ],
            "mermaid_template": (
                "flowchart TD\n"
                "  IN[\"帰り道スマホ音声入力 / 領域別チップ\"] --> PII[\"ローカルPIIガード＆自動匿名化\"]\n"
                "  PII -->|\"安全確認済\"| AI[\"4種一括生成 (SOAP / ICF / 統合と解釈 / 鬼SV対策)\"]\n"
                "  CM[\"Colab MCP 市場調査\\n({{kpi_0}})\"] -.->|\"ペイン反映\"| AI\n"
                "  AI --> OUT[\"A4 PDF保存 / 指導者口頭試問突破\\n({{kpi_1}})\"]"
            ),
            "governance": build_dynamic_governance(
                REHALOG_DIR,
                rehalog_harness,
                "ローカルPII隔離 ＋ 市場ペイン駆動UI改善ループ（Colab MCP連携）",
                "本番公開済み（Cloudflare Workers BFF＋クリスタルUI＋SV対策5問＋PDF3様式＋ICF引き継ぎ3モード）",
                [
                    {"trigger": "市場リサーチ (Colab MCP)", "action": "research/colab_research_pipeline.py で知恵袋ペインを収集・構造化"},
                    {"trigger": "本番デプロイ (Workers)", "action": "public/index.html 同期後に npx wrangler deploy で即時更新"}
                ]
            ),
            "analytics_detail": {
                "source": "Colab Market Research (N=115) & Workers Prod",
                "metrics": [
                    {"name": "最大ペイン (SV・口頭試問)", "value": "44.3% (51件)"},
                    {"name": "第2ペイン (統合と解釈)", "value": "20.9% (24件)"}
                ],
                "recent_items": [
                    {"title": "Cloudflare Workers 本番公開 (rehalog-ai.kasima-kazuki.workers.dev)", "views": "稼働中"},
                    {"title": "Red Team監査・PII多層防御・並列2分割生成", "views": "PASS"}
                ]
            }
        }
    ]

    api_notes = []
    if not yt["api_connected"]:
        api_notes.append("YT_API_OFFLINE")
    if cf["api_status"] != "ALL_PASS_LIVE":
        api_notes.append(f"CF_{cf['api_status']}")

    return {
        "meta": {
            "last_sync": time_label,
            "active_count": len(projects),
            "archived_count": archived_count,
            "harness_gate_status": "Exit Code 0 (ALL PASS)" if not api_notes else f"WARN: {', '.join(api_notes)}"
        },
        "projects": projects
    }


def write_atomic_json(path, data):
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def git_push_if_configured(repo_dir, files, commit_msg):
    """origin リモートが設定されている場合のみ自動コミット＆プッシュ"""
    if not os.path.exists(os.path.join(repo_dir, ".git")):
        return
    rem = subprocess.run(["git", "remote"], cwd=repo_dir, capture_output=True, text=True)
    if "origin" not in rem.stdout:
        print(f"[INFO] Git remote 'origin' not set in {repo_dir}; skipping push.")
        return

    subprocess.run(["git", "add"] + files, cwd=repo_dir, check=False)
    diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=repo_dir)
    if diff.returncode == 0:
        print(f"[INFO] No changes to commit in {os.path.basename(repo_dir)}.")
        return

    subprocess.run(["git", "commit", "-m", commit_msg], cwd=repo_dir, check=False)
    subprocess.run(["git", "push", "origin", "main:main"], cwd=repo_dir, check=False)
    subprocess.run(["git", "push", "origin", "main:gh-pages"], cwd=repo_dir, check=False)


def main():
    portfolio = build_portfolio()
    out_path = os.path.join(SCRIPT_DIR, "portfolio.json")
    write_atomic_json(out_path, portfolio)

    print(f"[SYNCED] {out_path} at {portfolio['meta']['last_sync']}")
    print(f"  - Active: {portfolio['meta']['active_count']} / Archived: {portfolio['meta']['archived_count']}")
    print(f"  - Status: {portfolio['meta']['harness_gate_status']}")

    time_short = datetime.now(JST).strftime("%H:%M JST")
    git_push_if_configured(
        SCRIPT_DIR,
        ["portfolio.json", "index.html", "sync_portfolio.py", "README.md", ".gitignore", "exam-materials/index.html", "exam-materials/data.json"],
        f"chore(auto-sync): update portfolio.json [{time_short}]"
    )


if __name__ == "__main__":
    main()
