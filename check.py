"""第一步粗筛：SOURCE_GIST_ID 里的原始 IP -> Xray 实测 -> 有效的追加到 VALID_GIST_ID"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import check  # 复用 check.py 的测速逻辑，两个文件要放在同一目录

SOURCE_GIST_ID = os.environ["SOURCE_GIST_ID"].strip()
# (开关, 读取文件, 写入文件)
TASKS = [
    (check.ENABLE_DOMESTIC, "source_domestic_ip.txt", "valid_domestic_ip.txt"),
    (check.ENABLE_OVERSEAS, "source_overseas_ip.txt", "valid_overseas_ip.txt"),
]
WORKERS = int(os.environ.get("SCAN_WORKERS") or 30)
check.REQUEST_TIMEOUT = float(os.environ.get("SCAN_TIMEOUT") or 5)


def main():
    subprocess.run([check.XRAY_BIN, "version"], check=False)
    source = check.get_all_gist_files(SOURCE_GIST_ID)
    existing = check.get_all_gist_files(check.VALID_GIST_ID)
    payload = {}

    for enabled, name, out_name in TASKS:
        if not enabled:
            print(f"\n⏸️ 跳过：[{name}] 未开启")
            continue
        if name not in source:
            print(f"\n⚠️ 跳过：源 Gist 中没有 {name}")
            continue

        # 按 IP:端口 去重，保留原始行（含备注）
        lines = {}
        for line in check.get_content(source[name]).splitlines():
            key = line.split("#")[0].strip()
            if key:
                lines.setdefault(key, line.strip())

        print(f"\n--- 粗筛 [{name}]，共 {len(lines)} 个，并发 {WORKERS} ---")
        check.ERR_SAMPLES.clear()
        tasks = [(line, float("inf")) for line in lines.values()]
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            results = list(pool.map(check.test_vless_ip, tasks))

        valid = [task[0] for task, result in zip(tasks, results) if result]
        print(f"[{name}] 有效 {len(valid)} / {len(tasks)}")

        if valid:
            # 追加：原有行全部保留，只加入新的 IP:端口
            old = []
            if out_name in existing:
                old = check.get_content(existing[out_name]).splitlines()
            # 合并后整体按 IP:端口 去重，重复时保留最先出现的那行
            merged = {}
            for line in old + valid:
                key = line.split("#")[0].strip()
                if key:
                    merged.setdefault(key, line.strip())
            # 按名称（# 后面的备注）分组排序，组内保持原有先后顺序
            result = sorted(merged.values(), key=lambda line: line.partition("#")[2].strip())
            old_keys = {line.split("#")[0].strip() for line in old} - {""}
            print(f"[{out_name}] 原有 {len(old)} 行，新增 {len(result) - len(old_keys)} 个，去重后共 {len(result)} 个")
            if result != old:
                payload[out_name] = {"content": "\n".join(result)}
        else:
            for msg in check.ERR_SAMPLES:
                print("❌", msg)
            print(f"⚠️ [{name}] 没有有效 IP，保留原文件")

    check.update_gist_files(check.VALID_GIST_ID, payload)


if __name__ == "__main__":
    main()
