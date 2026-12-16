use tauri::AppHandle;
use std::io::Cursor;
use base64::Engine;
use base64::prelude::BASE64_STANDARD;
use xcap::Monitor;

use super::types::{ScreenObservation, ScreenshotFile, SystemInfo};
use sysinfo::{CpuRefreshKind, MemoryRefreshKind, RefreshKind, System};

pub struct ComputerService;

impl ComputerService {
	pub fn new() -> Self {
		Self
	}

	pub fn observe(&self, _app: &AppHandle) -> Result<ScreenObservation, String> {
		let now = current_time();
		let monitors = Monitor::all().map_err(|e| format!("Failed to get monitors: {}", e))?;
		
		let mut screenshots = Vec::new();
		let mut primary_base64 = None;
		let mut primary_physical_width = 0u32;
		let mut primary_physical_height = 0u32;
		let mut primary_scale_factor = 1.0f32;
		let mut primary_llm_width = 0u32;
		let mut primary_llm_height = 0u32;

		for monitor in &monitors {
			let mon_id = monitor.id().unwrap_or(0);
			let is_pri = monitor.is_primary().unwrap_or(false);
			let scale_factor = monitor.scale_factor().unwrap_or(1.0);

			// Capture monitor image
			match monitor.capture_image() {
				Ok(rgba_img) => {
					let physical_width = rgba_img.width();
					let physical_height = rgba_img.height();

					let logical_width = if scale_factor > 0.0 {
						(physical_width as f32 / scale_factor).round() as u32
					} else {
						physical_width
					};
					let logical_height = if scale_factor > 0.0 {
						(physical_height as f32 / scale_factor).round() as u32
					} else {
						physical_height
					};

					// In-memory downscale for fast Vision LLM tokens: max dimension 1280px
					let max_dim = 1280.0f32;
					let max_current = physical_width.max(physical_height) as f32;
					let (llm_image_width, llm_image_height, img_to_encode) = if max_current > max_dim {
						let scale = max_dim / max_current;
						let target_w = ((physical_width as f32 * scale).round() as u32).max(1);
						let target_h = ((physical_height as f32 * scale).round() as u32).max(1);
						let resized = image::imageops::resize(
							&rgba_img,
							target_w,
							target_h,
							image::imageops::FilterType::Triangle,
						);
						(target_w, target_h, resized)
					} else {
						(physical_width, physical_height, rgba_img)
					};

					let mut buffer = Vec::new();
					let mut cursor = Cursor::new(&mut buffer);

					// Write as JPEG for compact vision transmission
					if let Err(_) = img_to_encode.write_to(&mut cursor, image::ImageFormat::Jpeg) {
						// Fallback to PNG if JPEG encoding fails
						let _ = img_to_encode.write_to(&mut Cursor::new(&mut buffer), image::ImageFormat::Png);
					}

					let b64 = BASE64_STANDARD.encode(&buffer);

					if primary_base64.is_none() || is_pri {
						primary_base64 = Some(b64.clone());
						primary_physical_width = physical_width;
						primary_physical_height = physical_height;
						primary_scale_factor = scale_factor;
						primary_llm_width = llm_image_width;
						primary_llm_height = llm_image_height;
					}

					screenshots.push(ScreenshotFile {
						id: format!("screen-{}", mon_id),
						display_id: mon_id.to_string(),
						path: String::new(),
						width: physical_width,
						height: physical_height,
						physical_width,
						physical_height,
						logical_width,
						logical_height,
						scale_factor,
						llm_image_width,
						llm_image_height,
						format: "image/jpeg".to_string(),
						captured_at: now,
						data_base64: Some(b64),
					});
				}
				Err(e) => {
					eprintln!("Warning: failed to capture monitor {}: {}", mon_id, e);
				}
			}
		}

		Ok(ScreenObservation {
			observation_id: format!("observation-{}", now),
			platform: std::env::consts::OS.to_string(),
			screenshots,
			captured_at: now,
			primary_base64,
			primary_physical_width,
			primary_physical_height,
			primary_scale_factor,
			primary_llm_width,
			primary_llm_height,
		})
	}

	pub fn system_info(&self) -> SystemInfo {
		let refresh_kind = RefreshKind::nothing()
			.with_cpu(CpuRefreshKind::everything())
			.with_memory(MemoryRefreshKind::everything());
		let mut system = System::new_with_specifics(refresh_kind);
		system.refresh_cpu_all();
		system.refresh_memory();
		let cpu_name = system
			.cpus()
			.first()
			.map(|cpu| cpu.brand().to_string())
			.unwrap_or_else(|| "Unknown CPU".to_string());

		SystemInfo {
			platform: std::env::consts::OS.to_string(),
			hostname: System::host_name().unwrap_or_else(|| "Unknown host".to_string()),
			cpu_name,
			cpu_usage: system.global_cpu_usage(),
			logical_cores: system.cpus().len(),
			memory_used_bytes: system.used_memory(),
			memory_total_bytes: system.total_memory(),
			uptime_seconds: System::uptime(),
		}
	}
}

fn current_time() -> u64 {
	std::time::SystemTime::now()
		.duration_since(std::time::UNIX_EPOCH)
		.map(|duration| duration.as_secs())
		.unwrap_or_default()
}
