# fundgz 与 pingzhongdata 一手探测（orchestrator 直测）
- url: https://fundgz.1234567.com.cn/js/000001.js + https://fund.eastmoney.com/pingzhongdata/000001.js
- fetched: 2026-10-30（约 14:0x CST，探测自本机 curl）

## fundgz（华夏成长 000001）

- `curl -H "User-Agent: Mozilla/5.0..." -H "Referer: https://fund.eastmoney.com/" https://fundgz.1234567.com.cn/js/000001.js`
- 结果：**HTTP 200，3924 字节，响应体是 HTML 错误页**（`<title>页面未找到 - 东方财富网</title>`），非 JSONP
- 语义：资源级下线（软 404）——与 GoFundBot issue「接口返回的是 不存在」[S2] 精确吻合；非 403 封禁、非限流
- 结论：**fundgz 通道确认死亡（一手）**

## pingzhongdata（同基金）

- `curl ... https://fund.eastmoney.com/pingzhongdata/000001.js`
- 结果：**HTTP 200，764,371 字节**；`Data_netWorthTrend` 存在（完整净值序列，首条 x=1008604800000 即 2001-12）；`fS_name = "华夏成长混合"`
- 结论：**pingzhongdata 日净值接口确认存活（一手）**，FCLI 当前生产路径有效

## 意义

verifier lead 指出的最强反驳（全程 0 次一手探测、失效证据全二手）就此闭合。归因仍无法从本探测得出（软 404 页面不含原因），"监管下架"仍是单源说法。
