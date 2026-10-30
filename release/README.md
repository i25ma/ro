# 发布签名（私有期）

## 这个文件是什么

`cosign.pub` 是**私有期发布产物的签名公钥** —— 仓库自有的那把，不在 Sigstore 任何
服务里注册过。

它是验签的**信任锚**：验证方拿这把公钥验签，因此它必须**在仓里、必须能被审阅**。
放在 GitHub Release 附件里是不行的 —— 能同时换掉附件和签名等于没签。

## 为什么需要它（而不是直接用 keyless）

公开仓的发布链用 **cosign keyless**（OIDC 身份绑定）：证书由 Fulcio 签发，证书里
带着「是哪个仓库的哪条流水线签的」，因此不需要存任何私钥。这是公开期的正确做法。

但仓库还私有的时候，keyless 有两个**不可接受**的性质：

1. **仓库身份会进公开的证书透明日志。**
   Fulcio 签发的证书带公开 CT 日志的 SCT，证书里含仓库 URI
   （仓库名 / workflow 路径 / tag）。CT 日志是公开且可检索的（crt.sh 之类的索引器
   能查到）→ **仓库还没开放，名字就已经公开了**。
   关掉 Rekor 的 tlog 上传**关不掉这一条** —— 它是另一本账。

2. **签名不是永久可验的。**
   keyless 证书有效期很短，而「证书签发时刻」这个时间锚原本来自 Rekor 条目里的
   `integratedTime`。私有期不写 Rekor，就少了这个锚 → 证书过期后验签会以
   `expected a signed timestamp to verify an expired certificate` 失败。

仓库自有密钥**同时解决这两条**：不产生任何证书 → 不进任何公开日志；
没有证书 → 没有过期 → 签名永久可验。

代价是**身份绑定方式变了**：私有期不再有 Fulcio 证书，身份由「谁持有私钥」决定
（私钥只存在于 GitHub Secret 里，不落仓）。

## 两期模型

| | 私有期（仓库未开放） | 公开期（仓库开放后） |
|---|---|---|
| 签名方式 | 仓库自有密钥（`--key`） | keyless（OIDC） |
| 写 Rekor | 否 | 是 |
| SLSA provenance | 不跑 | 跑 |
| 验签 | `--key cosign.pub` | `--certificate-identity-regexp` + `--certificate-oidc-issuer` |
| 签名可验多久 | **永久** | 永久（tlog 条目是时间锚） |

**切换是自动的**：由 `REPO_IS_PUBLIC`（= 仓库可见性）驱动，仓库开放后完整供应链证明
自动恢复，不依赖任何人记得把开关改回来。

两期的模型不许混 —— 公开仓的门禁 `scripts/check-release-plan.sh` 有断言 14 盯着，
并配 13 个变异用例（拆掉任一条保护即当场报红并点名正确理由）。

## 私钥在哪

**不在这个仓库里。** 私钥只存在于 GitHub Secret `COSIGN_PRIVATE_KEY`
（口令在 `COSIGN_PASSWORD`）。本机的那份在仓库之外，用完即删。

## 怎么验一个私有期产物

```bash
cosign verify-blob \
  --bundle <产物>.sigstore.json \
  --key release/cosign.pub \
  --insecure-ignore-tlog \
  <产物>
```

`--insecure-ignore-tlog` 是**必须**的：私有期没有写 Rekor，bundle 里没有条目，
不带这个开关 cosign 会去 Rekor 查条目并以
`signature not found in transparency log` 失败。

（本机用 cosign v2.4.1 受控实测过：签名、验签、防串签、防伪造、公钥不在仓里
这五种情况都验过。）
