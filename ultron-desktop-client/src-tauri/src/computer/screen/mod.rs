use super::types::ScreenInfo;

pub trait ScreenAdapter {
	fn list_screens(&self) -> Result<Vec<ScreenInfo>, String>;
}
