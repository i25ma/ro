//! `ro-cli upload` - publish a plan to a server.
//!
//! # The boundary that matters
//!
//! This command lives in the **open-source** CLI, but the server it talks to
//! is **not** part of this repository, and there is **no default endpoint**.
//! Everything is configuration:
//!
//! | variable | meaning |
//! |---|---|
//! | `RO_UPLOAD_ENDPOINT` | server root, e.g. `https://api.example.com` |
//! | `RO_UPLOAD_TOKEN` | bearer token - **only** from the environment |
//! | `RO_UPLOAD_TENANT` | multi-tenant identifier (optional) |
//!
//! The token is deliberately **not** a command line flag: command line
//! arguments end up in shell history and in the process list.
//!
//! The wire protocol is public - see `spec/upload-protocol.md`. Anyone can
//! implement a server against it. The paid capability is the hosted service,
//! not the protocol.

use crate::output::{self, CommandError, OutputFormat};
use ro_build::decode::decode;
use serde::Serialize;
use std::path::{Path, PathBuf};

/// Environment variable holding the server root.
const ENV_ENDPOINT: &str = "RO_UPLOAD_ENDPOINT";
/// Environment variable holding the bearer token.
const ENV_TOKEN: &str = "RO_UPLOAD_TOKEN";
/// Environment variable holding the tenant.
const ENV_TENANT: &str = "RO_UPLOAD_TENANT";

/// `ro-cli upload <plan.bin>`
#[derive(Debug, clap::Args)]
pub struct UploadArgs {
    /// The plan to publish.
    pub plan: PathBuf,

    /// Override the server root (the environment variable wins if both are set
    /// and disagree? No - the flag wins; the variable is the default).
    #[arg(long)]
    pub endpoint: Option<String>,

    /// Build and print the payload, but send nothing.
    #[arg(long)]
    pub dry_run: bool,

    /// HTTP timeout in seconds.
    #[arg(long, default_value_t = 30)]
    pub timeout: u64,
}

/// The JSON payload of an upload.
#[derive(Debug, Serialize)]
struct UploadPayload {
    ok: bool,
    dry_run: bool,
    endpoint: String,
    request: serde_json::Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    response: Option<serde_json::Value>,
}

pub fn run(args: UploadArgs, format: OutputFormat) -> Result<(), CommandError> {
    let bytes = output::read_file(&args.plan)?;
    let decoded =
        decode(&bytes).map_err(|e| CommandError::validation("malformed_plan", e.to_string()))?;

    let endpoint = args
        .endpoint
        .clone()
        .or_else(|| std::env::var(ENV_ENDPOINT).ok())
        .unwrap_or_default();

    if endpoint.is_empty() {
        return Err(CommandError::io(format!(
            "未配置服务端地址：请设置环境变量 `{ENV_ENDPOINT}`，或用 `--endpoint` 指定。\n\
             （开源 CLI 不内置任何默认地址——服务端由你自己选择或部署。）"
        )));
    }
    let endpoint = endpoint.trim_end_matches('/').to_string();

    let request = build_request(&decoded, &bytes, &args.plan);
    let url = format!("{endpoint}/api/v1/plans");

    if args.dry_run {
        let body = serde_json::to_string_pretty(&request).unwrap_or_default();
        let payload = UploadPayload {
            ok: true,
            dry_run: true,
            endpoint: url.clone(),
            request: request.clone(),
            response: None,
        };
        match format {
            OutputFormat::Json => output::emit("upload", payload),
            OutputFormat::Text => {
                eprintln!("--dry-run：不会发出任何网络请求。");
                eprintln!("目标：POST {url}");
                eprintln!("{body}");
            }
        }
        return Ok(());
    }

    let token = std::env::var(ENV_TOKEN).map_err(|_| {
        CommandError::io(format!(
            "未配置访问令牌：请设置环境变量 `{ENV_TOKEN}`。\n\
             （令牌只从环境变量读取——不接受命令行参数，避免进入 shell history。）"
        ))
    })?;

    let tenant = std::env::var(ENV_TENANT).unwrap_or_else(|_| "default".to_string());

    let body = serde_json::to_vec(&request)
        .map_err(|e| CommandError::internal(format!("无法序列化请求体: {e}")))?;

    let agent = ureq::AgentBuilder::new()
        .timeout(std::time::Duration::from_secs(args.timeout))
        .build();

    let response = agent
        .post(&url)
        .set("Content-Type", "application/json; charset=utf-8")
        .set("Authorization", &format!("Bearer {token}"))
        .set("X-RO-Tenant", &tenant)
        .set("X-RO-Protocol-Version", "1")
        .send_bytes(&body);

    match response {
        Ok(resp) => {
            let status = resp.status();
            let text = resp.into_string().unwrap_or_default();
            let parsed: serde_json::Value =
                serde_json::from_str(&text).unwrap_or_else(|_| serde_json::json!({ "raw": text }));
            let payload = UploadPayload {
                ok: true,
                dry_run: false,
                endpoint: url,
                request,
                response: Some(parsed.clone()),
            };
            match format {
                OutputFormat::Json => output::emit("upload", payload),
                OutputFormat::Text => {
                    eprintln!("上传成功（HTTP {status}）。");
                    eprintln!(
                        "{}",
                        serde_json::to_string_pretty(&parsed).unwrap_or_default()
                    );
                }
            }
            Ok(())
        }
        Err(ureq::Error::Status(status, resp)) => {
            // 4xx / 5xx with a body: the protocol defines `error.code`.
            let text = resp.into_string().unwrap_or_default();
            let parsed: serde_json::Value =
                serde_json::from_str(&text).unwrap_or_else(|_| serde_json::json!({ "raw": text }));
            let kind = parsed
                .get("error")
                .and_then(|e| e.get("code"))
                .and_then(|c| c.as_str())
                .unwrap_or("SERVER_ERROR")
                .to_string();
            let message = parsed
                .get("error")
                .and_then(|e| e.get("message"))
                .and_then(|m| m.as_str())
                .unwrap_or("服务端拒绝了请求")
                .to_string();
            Err(
                CommandError::validation(&kind, format!("HTTP {status}: {message}"))
                    .with_details(parsed),
            )
        }
        Err(e) => Err(CommandError::io(format!("上传失败: {e}"))),
    }
}

/// Build the request body described by `spec/upload-protocol.md` §3.2.
fn build_request(
    decoded: &ro_build::decode::DecodedPlan,
    bytes: &[u8],
    plan_path: &Path,
) -> serde_json::Value {
    let header = &decoded.header;
    let static_start = header.static_offset as usize;
    let static_end = static_start + header.static_len as usize;
    let dynamic_start = header.dynamic_offset as usize;
    let dynamic_end = dynamic_start + header.dynamic_len as usize;

    let static_b64 = base64_encode(&bytes[static_start..static_end]);
    let dynamic_b64 = base64_encode(&bytes[dynamic_start..dynamic_end]);

    let sdks: Vec<serde_json::Value> = decoded
        .entries
        .iter()
        .map(|e| {
            serde_json::json!({
                "sdk_id": e.sdk_id,
                "adapter_id": e.adapter_id,
                "trigger": e.trigger,
                "priority": e.priority,
                "requires_mask": e.requires_mask,
                "deps_mask": e.deps_mask,
                // ⚠️ **这里必须发整数，不能发布尔。**
                //
                // 计划二进制里 `SdkEntry.enabled` 是 `bool`（静态段把它打包成一个 bit），
                // 但**上线路径**要求的是整数 0/1 —— 公开协议 `spec/upload-protocol.md`
                // §3.2 的 `plan.sdks[]` 示例写的是 `"enabled": 1`，服务端 `PlanSdk.enabled`
                // 的类型也是 `i32`。
                //
                // 直接透传 `e.enabled` 会让 JSON 里出现 `true`，服务端反序列化直接
                // 400：`invalid type: boolean true, expected i32`。
                // **整条 upload 链路因此完全不可用**，而客户端与服务端各自的
                // 单测都是绿的 —— 各自自洽不等于彼此一致。
                "enabled": if e.enabled { 1 } else { 0 },
            })
        })
        .collect();

    serde_json::json!({
        "protocol_version": 1,
        "plan": {
            "plan_id": output::uuid(&header.plan_id),
            "static_hash": output::hex(&header.static_hash),
            "format_version": header.format_version,
            "core_abi_version": header.core_abi_version,
            "sdk_count": decoded.static_segment.entry_count,
            "sdks": sdks,
        },
        "segments": {
            "static_base64": static_b64,
            "dynamic_base64": dynamic_b64,
        },
        "source": {
            "plan_file": plan_path
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_default(),
            "cli_version": env!("CARGO_PKG_VERSION"),
        },
    })
}

/// Standard base64 with padding.
fn base64_encode(data: &[u8]) -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for chunk in data.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = *chunk.get(1).unwrap_or(&0) as u32;
        let b2 = *chunk.get(2).unwrap_or(&0) as u32;
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(ALPHABET[(n >> 18) as usize & 63] as char);
        out.push(ALPHABET[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 {
            ALPHABET[(n >> 6) as usize & 63] as char
        } else {
            '='
        });
        out.push(if chunk.len() > 2 {
            ALPHABET[n as usize & 63] as char
        } else {
            '='
        });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::base64_encode;

    #[test]
    fn base64_matches_rfc4648_vectors() {
        assert_eq!(base64_encode(b""), "");
        assert_eq!(base64_encode(b"f"), "Zg==");
        assert_eq!(base64_encode(b"fo"), "Zm8=");
        assert_eq!(base64_encode(b"foo"), "Zm9v");
        assert_eq!(base64_encode(b"foob"), "Zm9vYg==");
        assert_eq!(base64_encode(b"fooba"), "Zm9vYmE=");
        assert_eq!(base64_encode(b"foobar"), "Zm9vYmFy");
    }
}
