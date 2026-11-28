#!/usr/bin/env python3
"""Merge a supplied LEDE config with the original seeds; not required by Actions."""
import argparse
import importlib.util
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("configure", ROOT / "scripts/configure.py")
config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=ROOT / "docs/config-inputs",
                        help="Directory with lede.config and original r2s/common/extra seeds")
    parser.add_argument("--report", type=Path, default=None,
                        help="Optional Markdown merge report path")
    parser.add_argument("--output", type=Path, required=True,
                        help="Custom overlay output; do not overwrite the EC20-only seed")
    args = parser.parse_args()
    if args.output.resolve() == (ROOT / "r2s-ec20.config.seed").resolve():
        parser.error("r2s-ec20.config.seed is reserved for the R2S base plus EC20 dependencies")
    inputs = args.inputs
    for name in ("lede.config", "r2s.config.seed", "common.seed", "extra_packages.seed"):
        if not (inputs / name).is_file():
            parser.error(f"Missing input {inputs / name}; provide snapshots with --inputs. GitHub Actions merges the committed base seeds and EC20 overlay.")
    current = config.parse_config((inputs / "lede.config").read_text(encoding="utf-8"))
    merged = dict(current)
    changes = []
    # Current configuration wins for scalars/features. Old packages disabled in
    # the current config are intentionally revived as m, per user preference.
    aliases = {"kmod-gpu-lima": "kmod-drm-lima", "wget": "wget-ssl"}
    for filename in ("r2s.config.seed", "common.seed", "extra_packages.seed"):
        for key, value in config.parse_config((inputs / filename).read_text(encoding="utf-8")).items():
            if not key.startswith("CONFIG_PACKAGE_") or value not in ("y", "m"):
                continue
            name = key.removeprefix("CONFIG_PACKAGE_")
            if config.is_samba(name) or re.search(r"_INCLUDE_|^dnsmasq_full_", name):
                continue
            name = aliases.get(name, name)
            key = "CONFIG_PACKAGE_" + name
            if merged.get(key, "n") == "n":
                merged[key] = "m"
                changes.append((filename, name, "optional (=m)"))
    removed = []
    for key in merged:
        if config.is_samba(key):
            if key.startswith("CONFIG_PACKAGE_") and merged[key] in ("y", "m"):
                removed.append(key.removeprefix("CONFIG_PACKAGE_"))
            merged[key] = "n"
    # Both slim generation and reproducibility depend on a standalone builder.
    overrides = {
        "CONFIG_DEVEL": "y", "CONFIG_IB": "y", "CONFIG_IB_STANDALONE": "y",
        "CONFIG_CCACHE": "y", "CONFIG_TARGET_OPTIONS": "y",
        "CONFIG_TARGET_ROOTFS_EXT4FS": "y", "CONFIG_TARGET_IMAGES_GZIP": "y",
        "CONFIG_TARGET_ROOTFS_SQUASHFS": "n", "CONFIG_TESTING_KERNEL": "n",
        "CONFIG_SIGNED_PACKAGES": "y", "CONFIG_SIGNATURE_CHECK": "y",
    }
    # DNS server variants install the same files. Keep the selected full variant;
    # build other variants as optional packages, never in the rootfs together.
    overrides.update({"CONFIG_PACKAGE_dnsmasq": "m", "CONFIG_PACKAGE_dnsmasq-dhcpv6": "m"})
    merged.update(overrides)
    required = config.package_list(ROOT / "r2s-ec20.slim.packages")
    for name in required:
        merged["CONFIG_PACKAGE_" + name] = "y"
    baseline = config.load_seed(ROOT, "r2s")
    overlay = config.render_overlay(baseline, merged, required)
    args.output.write_text(overlay, encoding="utf-8", newline="\n")
    report = ["# 配置合并记录", "", "输入：用户 lede/.config（快照）和原始 r2s/common/extra seeds。", "",
              "当前配置的目标、优化参数、BusyBox、库功能和包选择优先；原 seed 中当前禁用的组件转为可选包。", "",
              "构建覆盖：启用 ImageBuilder、standalone、ccache、签名；核心 slim 包强制 y。", "",
              "dnsmasq 与 dnsmasq-dhcpv6 改为 m，镜像保留 dnsmasq-full，避免安装同路径文件。", "",
              "旧 kmod-gpu-lima 映射到 kmod-drm-lima；wget 映射到 wget-ssl。其他失效可选项在 Actions 中按当前上游 metadata 报告并跳过。", "",
              "## 移除的 Samba/ksmbd 组件", ""]
    report += [f"- `{name}`" for name in sorted(removed)]
    report += ["", "## 从旧 seed 保留为可选的组件", "", "| 来源 | 包名 | 处理 |", "| --- | --- | --- |"]
    report += [f"| {filename} | `{name}` | {action} |" for filename, name, action in changes]
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text("\n".join(report) + "\n", encoding="utf-8", newline="\n")
    config.verify_config(config.render_config(merged), required)
    print(f"Merged {len(merged)} symbols; {len(changes)} optional additions; removed {len(removed)} Samba/ksmbd selections.")


if __name__ == "__main__":
    main()
