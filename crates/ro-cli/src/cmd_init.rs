//! `ro-cli init` - scan a project for known SDKs and emit an `orchestrator.yaml`
//! template.
//!
//! # What this does *not* do
//!
//! It does **not** decide your orchestration. The template it emits contains:
//!
//! * the SDKs it found (and where it found them - **relative paths only**),
//! * the adapter each SDK should use (derived from the platform),
//! * a compliance-driven `requires: [consent]` for SDKs that legally need it,
//! * everything else at the **schema default**.
//!
//! It deliberately does **not** emit a per-SDK `trigger` recommendation or an
//! `init_cost` estimate: those are empirical judgements, and empirical
//! judgements live in the cloud, not in the open-source tree (ADR-007).

use crate::output::{self, CommandError, OutputFormat};
use ro_build::spec::SpecTables;
use ro_scan::deps::{scan_project, Ecosystem};
use serde::Serialize;
use std::collections::BTreeMap;
use std::path::PathBuf;

/// `ro-cli init`
#[derive(Debug, clap::Args)]
pub struct InitArgs {
    /// The project root to scan. Defaults to the current directory.
    #[arg(long, default_value = ".")]
    pub path: PathBuf,

    /// Where to write the template. Defaults to stdout.
    #[arg(long)]
    pub out: Option<PathBuf>,

    /// Which platform's adapters to use: `android`, `ios`, or `auto`.
    ///
    /// `auto` derives the platform from where the dependency was found
    /// (Gradle -> android, CocoaPods / SwiftPM -> ios).
    #[arg(long, default_value = "auto")]
    pub platform: String,

    /// Template detail level: `full` (with comments) or `minimal`.
    #[arg(long, default_value = "full")]
    pub template: String,
}

/// The JSON payload of `init`.
#[derive(Debug, Serialize)]
struct InitPayload {
    root: String,
    files_scanned: usize,
    /// SDKs that were found, in enum order.
    found: Vec<FoundSdk>,
    /// SDKs that were not found (still listed, so the user knows what was checked).
    not_found: Vec<String>,
    out: Option<String>,
    caveat: &'static str,
}

#[derive(Debug, Clone, Serialize)]
struct FoundSdk {
    sdk_id: u32,
    id: String,
    display_name: String,
    platform: String,
    adapter: String,
    /// The dependency coordinate that matched.
    coordinate: String,
    /// **Relative** path of the file it was found in.
    file: String,
    line: u32,
    /// Why `requires: [consent]` was (or was not) emitted.
    requires_consent: bool,
    requires_consent_reason: String,
}

pub fn run(args: InitArgs, format: OutputFormat) -> Result<(), CommandError> {
    if !args.path.is_dir() {
        return Err(CommandError::io(format!(
            "扫描路径不是一个目录: {}",
            args.path.display()
        )));
    }
    let tables = SpecTables::load().map_err(CommandError::internal)?;
    let scan = scan_project(&args.path, &tables.sdk_file.sdks);

    // sdk_id -> (platform, hit)
    let mut chosen: BTreeMap<u32, (String, ro_scan::deps::DependencyHit)> = BTreeMap::new();
    for hit in &scan.hits {
        let platform = match args.platform.as_str() {
            "android" => "android".to_string(),
            "ios" => "ios".to_string(),
            "auto" => match hit.ecosystem {
                Ecosystem::Gradle | Ecosystem::VersionCatalog => "android".to_string(),
                Ecosystem::CocoaPods | Ecosystem::SwiftPm => "ios".to_string(),
            },
            other => {
                return Err(CommandError::validation(
                    "bad_platform",
                    format!("`--platform` 只接受 android / ios / auto，收到 `{other}`"),
                ))
            }
        };
        chosen
            .entry(hit.sdk_id)
            .or_insert_with(|| (platform, hit.clone()));
    }

    let mut found = Vec::new();
    for (sdk_id, (platform, hit)) in &chosen {
        let sdk = tables
            .sdk_file
            .sdks
            .iter()
            .find(|s| s.sdk_id == *sdk_id)
            .ok_or_else(|| CommandError::internal(format!("枚举表缺少 sdk_id={sdk_id}")))?;
        let adapter = tables
            .adapters_for_sdk(*sdk_id)
            .into_iter()
            .find(|a| a.platform == *platform)
            .map(|a| a.artifact.clone())
            .ok_or_else(|| {
                CommandError::validation(
                    "no_adapter",
                    format!(
                        "SDK `{}` 没有 {} 平台的适配器；请先在 spec/adapter-enum.json 登记",
                        sdk.id, platform
                    ),
                )
            })?;

        let (requires_consent, requires_consent_reason) = if sdk.requires_consent_by_default {
            (
                true,
                "该 SDK 属于需要用户同意才能启动的类别（合规要求，非性能判断）".to_string(),
            )
        } else {
            (
                false,
                "该 SDK 未声明需要同意门闩；如业务上需要请自行添加".to_string(),
            )
        };

        found.push(FoundSdk {
            sdk_id: *sdk_id,
            id: sdk.id.clone(),
            display_name: sdk.display_name.clone(),
            platform: platform.clone(),
            adapter,
            coordinate: hit.coordinate.clone(),
            file: hit.file.clone(),
            line: hit.line,
            requires_consent,
            requires_consent_reason,
        });
    }

    let not_found: Vec<String> = tables
        .sdk_file
        .sdks
        .iter()
        .filter(|s| !chosen.contains_key(&s.sdk_id))
        .map(|s| s.id.clone())
        .collect();

    let yaml = render_template(&found, &tables, args.template.as_str());

    match &args.out {
        Some(path) => {
            output::write_file(path, yaml.as_bytes())?;
            if format == OutputFormat::Json {
                output::emit(
                    "init",
                    InitPayload {
                        root: args.path.display().to_string(),
                        files_scanned: scan.files_scanned,
                        found: found.clone(),
                        not_found,
                        out: Some(path.display().to_string()),
                        caveat: ro_scan::DEPENDENCY_CAVEAT,
                    },
                );
            } else {
                eprintln!(
                    "已生成 {}（发现 {} 个已知 SDK，扫描了 {} 个构建文件）",
                    path.display(),
                    found.len(),
                    scan.files_scanned
                );
                for f in &found {
                    eprintln!(
                        "  · {:<20} {} ({})",
                        f.id,
                        f.coordinate,
                        f.file
                    );
                }
            }
        }
        None => {
            print!("{yaml}");
        }
    }
    Ok(())
}

/// Render the template.
fn render_template(found: &[FoundSdk], tables: &SpecTables, level: &str) -> String {
    let minimal = level == "minimal";
    let mut s = String::new();

    if !minimal {
        s.push_str(
            "# orchestrator.yaml —— RO 编排配置\n\
             #\n\
             # 本文件由 `ro-cli init` 生成，请按业务实际调整后再提交。\n\
             #\n\
             # 三个正交的调度维度：\n\
             #   trigger   —— 时间维度：consent | firstFrame | idle | manual\n\
             #   requires  —— 状态维度：consent | login\n\
             #   dependsOn —— 顺序维度：其它 SDK 的 id\n\
             #\n\
             # dependsOn 形成依赖图，构建期做拓扑排序；成环会在 `ro-cli validate` 报 E006。\n\
             # 被依赖方被跳过时，依赖方会连带跳过（reason=depend_blocked），这条语义不可配置。\n\
             #\n\
             # 校验：`ro-cli validate orchestrator.yaml`\n\
             # 编译：`ro-cli build orchestrator.yaml --out plan.bin`\n",
        );
    }

    s.push_str("\nversion: 1\n");

    s.push_str(
        "\nbudgets:\n\
         \x20 # 冷启动 p95 预算（毫秒）\n\
         \x20 coldStartP95Ms: 2000\n\
         \x20 # 单次 init 的总预算（毫秒）——必须 >= initTimeoutMs，否则报 E011\n\
         \x20 initBudgetMs: 350\n\
         \x20 # 包体增量预算（KB）\n\
         \x20 sizeBudgetKb: 300\n\
         \x20 # 单个 SDK 的 init 超时（毫秒）\n\
         \x20 initTimeoutMs: 300\n",
    );

    s.push_str(
        "\nconsent:\n\
         \x20 # att = iOS ATT；cmp = Android CMP；manual = 业务自己上报同意结果\n\
         \x20 mode: att\n\
         \x20 # 等待同意状态的超时（毫秒）\n\
         \x20 timeoutMs: 800\n\
         \x20 # 下面三项是安全默认值，被 schema 锁定，写别的值会报 E003\n\
         \x20 onTimeout: deny\n\
         \x20 onDeny: skip\n\
         \x20 onRevoke: skip\n",
    );

    s.push_str("\nsdks:\n");
    if found.is_empty() {
        s.push_str(
            "  # 没有扫描到已知 SDK。手工添加示例：\n\
             \x20 # - id: appsflyer\n\
             \x20 #   adapter: ro-adapter-appsflyer-android\n\
             \x20 #   trigger: firstFrame\n\
             \x20 #   requires:\n\
             \x20 #     - consent\n",
        );
        return s;
    }

    for f in found {
        s.push_str(&format!("  - id: {}\n", f.id));
        s.push_str(&format!("    adapter: {}\n", f.adapter));
        if !minimal {
            s.push_str(&format!(
                "    # 发现于 {}:{}（{}）\n",
                f.file, f.line, f.coordinate
            ));
        }
        s.push_str(
            "    # 时间维度：consent | firstFrame | idle | manual\n\
             \x20   trigger: firstFrame\n",
        );
        if f.requires_consent {
            s.push_str("    # 状态维度：该 SDK 依法需要用户同意才能启动\n");
            s.push_str("    requires:\n      - consent\n");
        } else {
            s.push_str("    # 状态维度：当前无需状态条件；需要时填 consent / login\n");
            s.push_str("    requires: []\n");
        }
        s.push_str(
            "    # 顺序维度：列出必须先初始化的其它 SDK id\n\
             \x20   dependsOn: []\n",
        );
        s.push_str("    # 同一拓扑层内的执行顺序（0-999），不覆盖 dependsOn\n");
        s.push_str("    priority: 100\n");
        s.push_str("    # 是否允许在主线程初始化\n");
        s.push_str("    onMainThread: false\n");
        s.push_str("    # 条件等待超时（毫秒）；0 = 不等待\n");
        s.push_str("    conditionTimeoutMs: 0\n");
        s.push_str("    # 条件超时后的动作：skip | init_anyway（requires 含 consent 时只能 skip）\n");
        s.push_str("    onConditionTimeout: skip\n");
        s.push_str("    # 是否参与本次编排\n");
        s.push_str("    enabled: true\n");
    }

    // A trailing note pointing at the schema.
    let _ = tables;
    s
}
