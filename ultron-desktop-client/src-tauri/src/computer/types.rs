use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ScreenInfo {
    pub id: String,
    pub name: String,
    pub width: u32,
    pub height: u32,
    pub x: i32,
    pub y: i32,
    pub is_primary: bool,
    pub scale_factor: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ScreenshotFile {
    pub id: String,
    pub display_id: String,
    pub path: String,
    pub width: u32,
    pub height: u32,
    pub physical_width: u32,
    pub physical_height: u32,
    pub logical_width: u32,
    pub logical_height: u32,
    pub scale_factor: f32,
    pub llm_image_width: u32,
    pub llm_image_height: u32,
    pub format: String,
    pub captured_at: u64,
    pub data_base64: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ScreenObservation {
    pub observation_id: String,
    pub platform: String,
    pub screenshots: Vec<ScreenshotFile>,
    pub captured_at: u64,
    pub primary_base64: Option<String>,
    pub primary_physical_width: u32,
    pub primary_physical_height: u32,
    pub primary_scale_factor: f32,
    pub primary_llm_width: u32,
    pub primary_llm_height: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SystemInfo {
    pub platform: String,
    pub hostname: String,
    pub cpu_name: String,
    pub cpu_usage: f32,
    pub logical_cores: usize,
    pub memory_used_bytes: u64,
    pub memory_total_bytes: u64,
    pub uptime_seconds: u64,
}
