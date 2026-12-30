# 更新记录 / Changelog

## 1.1.0

感谢 [@lily-880](https://github.com/lily-880) 提交 #84–#90。下列内容包括原始修复和集成过程中新增的回归修复。

- **入口与生成**（#84、#88）修正 `argument-hint` 的 YAML 类型。列举 Skill 时跳过损坏的档案。合并时保留姓名等字段的字符串类型，完整写入后再替换旧版。
- **回滚**（#85）区分 `v1`、`v10` 与 `v1_beta`。同秒的多份备份分别保留，可以按完整快照名恢复。
- **微信与 QQ**（#86、#87）支持更多 CSV、HTML、本地 SQLite 和 MHT 导出。核对完整发送者名称，排除 MIME 附件。未命中时不把其他人的原文写成目标样本。
- **照片与社交媒体**（#89、#90）缺少 EXIF 时仍保留文件名，跳过无效坐标。改进中文编码识别，限制文本预览读取量，重复扫描时排除当前输出报告。
- **使用提醒**　同名联系人和只有收发方向的记录仍需人工核对。报告可能包含原文、路径和位置信息。请仅处理有权使用的资料，避免提交私有数据。

### English

Thanks to [@lily-880](https://github.com/lily-880) for PRs #84–#90. This version includes additional fixes found during integration.

- Skill headers preserve string values. Invalid profiles no longer interrupt listing, and generated skills replace the previous file only after a successful write.
- Rollbacks separate similar version labels and preserve snapshots created within the same second.
- WeChat and QQ imports support more formats and encodings, match complete sender names and exclude MIME attachments from chat samples.
- Photos without EXIF retain their filenames. Invalid GPS coordinates are omitted. Social previews use bounded reads and exclude the selected output report.
- Check duplicate names and direction-only exports manually. Reports can contain private messages, paths and locations. Keep them out of version control.

### 本地验证 / Local verification

```bash
python3 -m unittest discover -s tests -v
```

安装 Pillow 和 PyYAML 可覆盖可选测试。 / Install Pillow and PyYAML to enable the optional checks.
