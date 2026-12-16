use super::screen::ScreenAdapter;
use super::types::ScreenInfo;
use xcap::Monitor;

pub struct XCapScreenAdapter;

impl XCapScreenAdapter {
	pub fn new() -> Self {
		Self
	}
}

impl ScreenAdapter for XCapScreenAdapter {
	fn list_screens(&self) -> Result<Vec<ScreenInfo>, String> {
		let monitors = Monitor::all().map_err(|e| format!("Failed to list monitors: {}", e))?;
		let screens = monitors
			.into_iter()
			.map(|m| {
				let id_val = m.id().unwrap_or(0);
				let name_val = m.name().unwrap_or_else(|_| format!("Display-{}", id_val));
				ScreenInfo {
					id: id_val.to_string(),
					name: name_val,
					width: m.width().unwrap_or_default(),
					height: m.height().unwrap_or_default(),
					x: m.x().unwrap_or_default(),
					y: m.y().unwrap_or_default(),
					is_primary: m.is_primary().unwrap_or(false),
					scale_factor: m.scale_factor().unwrap_or(1.0),
				}
			})
			.collect();

		Ok(screens)
	}
}
