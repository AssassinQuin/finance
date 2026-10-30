# xalpha/xalpha/realtime.py (master)
- url: https://github.com/refraction-ray/xalpha/blob/master/xalpha/realtime.py
- fetched: 2026-10-30

## 事实
- master 分支文件存在，205 行（181 loc）；内容通过 raw 文件核验（raw.githubusercontent.com 同一文件的原始访问路径）。
- **调用 fundgz**：`class rtdata.__init__` 中 `url = "http://fundgz.1234567.com.cn/js/" + code + ".js"`，用 `rget` 请求后以正则 `"gsz":"(\d*\.\d*)"` 提取估算净值、`"name":"([^,]*)"` 提取基金名，再解析时间字段。整个文件中唯一的基金实时数据 URL，无备用源。
- **失效注释情况**：文件头部有模块级弃用注释——"# deprecated / 该模块与现在的主线进展关系不大，可用性不强 / xalpha 不应过度干涉通知或可能的自动交易部分 / 因此该模块可能随时不再支持"。但注释理由是模块定位问题（通知/自动交易），**并未提及 fundgz 接口本身失效**。
- 文件内其他函数（mail、rfundinfo、review、_format_addr）均不涉及其他实时行情 URL（无新浪 hq.sinajs / 腾讯 qt.gtimg 之类兜底）。
- 可信度：高（源码原文）。含义：xalpha 的 fund 实时监控走的是同一条已失效的 fundgz 通道，且该模块整体处于弃用状态，上游无修复动机。
