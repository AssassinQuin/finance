# leek-fund/src/explorer/fundService.ts (master)
- url: https://github.com/LeekHub/leek-fund/blob/master/src/explorer/fundService.ts
- fetched: 2026-10-30

## 事实
- master 分支该文件存在（无需回退 main 分支）；内容通过 raw 文件核验（raw.githubusercontent.com 同一文件的原始访问路径）。
- **仍然调用 fundgz**：`qryFundInfo(fundCode)` 中 `const url = \`https://fundgz.1234567.com.cn/js/${fundCode}.js?rt=1589463125600\``，经 Axios + `randHeader()` 随机请求头获取（rt 参数为写死的旧时间戳，非动态防缓存）。这是该文件中唯一的基金实时估值数据调用。
- 另一个数据接口是基金排行（非个股估值）：`FUND_RANK_API = http://vip.stock.finance.sina.com.cn/fund_center/data/jsonp.php/IO.XSRV2.CallbackList['hLfu5s99aaIUp7D4']/NetValueReturn_Service.NetValueReturnOpen?page=1&num=40&sort=form_year&asc=0&ccode=&type2=0&type3=`（新浪财经 JSONP，getRankFund 以 `]({` 截取解析）。
- 文件内未发现备用估值源、failover 逻辑或"fundgz 已失效"的注释；`qryFundInfo` 失败仅 console.error + reject('')。
- 代码第 83 行附近有对 leek-fund PR #390 的引用注释（历史改动痕迹）。
- 可信度：高（源码原文）。注意：这只证明 leek-fund master 代码"仍在调用 fundgz"，不证明该调用在 2026-10 仍能成功返回数据——结合 S1/S2/S3，此调用大概率同样受 fundgz 失效影响。
