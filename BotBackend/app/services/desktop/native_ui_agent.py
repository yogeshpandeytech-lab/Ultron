from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

try:
    import uiautomation as auto
    UIAUTOMATION_AVAILABLE = True
except ImportError:
    UIAUTOMATION_AVAILABLE = False
    logger.warning("uiautomation library is not available. Native UI inspection disabled.")

try:
    import pyautogui
    PYAUTOGUI_AVAILABLE = True
    pyautogui.FAILSAFE = True
except ImportError:
    PYAUTOGUI_AVAILABLE = False


class NativeUIAgent:
    """
    Native Windows UI Automation Agent.
    Finds UI elements, buttons, input fields, menus, and text on screen
    WITHOUT needing any Vision LLM or sending screenshots to cloud APIs.
    
    Uses Microsoft UI Automation (UIA) to inspect the native control hierarchy,
    extract exact pixel coordinates (left, top, right, bottom), and trigger
    mouse and keyboard actions deterministically in milliseconds.
    """

    def __init__(self) -> None:
        self.screen_width, self.screen_height = (1920, 1080)
        if PYAUTOGUI_AVAILABLE:
            try:
                size = pyautogui.size()
                self.screen_width = size.width
                self.screen_height = size.height
            except Exception:
                pass

    def is_available(self) -> bool:
        return UIAUTOMATION_AVAILABLE

    def get_screen_dimensions(self) -> dict[str, int]:
        return {"width": self.screen_width, "height": self.screen_height}

    def get_active_window_info(self) -> dict[str, Any]:
        """Returns details about the current foreground window."""
        if not UIAUTOMATION_AVAILABLE:
            return {"error": "uiautomation not installed"}

        try:
            fg = auto.GetForegroundControl()
            if not fg:
                return {"title": "Desktop", "process_id": 0, "rect": [0, 0, self.screen_width, self.screen_height]}

            rect = fg.BoundingRectangle
            return {
                "title": fg.Name,
                "class_name": fg.ClassName,
                "process_id": fg.ProcessId,
                "rect": [rect.left, rect.top, rect.right, rect.bottom] if rect else None,
            }
        except Exception as exc:
            logger.warning(f"Error querying active window: {exc}")
            return {"error": str(exc)}

    def find_element(
        self,
        target_name_or_text: str,
        *,
        control_type: str | None = None,
        window_title: str | None = None,
        exact_match: bool = False,
    ) -> dict[str, Any]:
        """
        Finds a screen element by name, text, or automation ID.
        Returns exact bounding box and center coordinates.
        """
        if not UIAUTOMATION_AVAILABLE:
            return {"found": False, "error": "uiautomation not installed"}

        target_lower = target_name_or_text.strip().lower()

        try:
            # Select root or specific window
            if window_title:
                root_window = auto.WindowControl(searchDepth=2, SubName=window_title)
            else:
                root_window = auto.GetForegroundControl() or auto.GetRootControl()

            if not root_window or not root_window.Exists(0, 0):
                root_window = auto.GetRootControl()

            # Search within tree
            found_control = None
            found_rect = None

            # Walk controls
            controls = root_window.GetChildren()
            queue = list(controls)
            depth_limit = 200

            visited = 0
            while queue and visited < depth_limit:
                ctrl = queue.pop(0)
                visited += 1

                try:
                    name = ctrl.Name or ""
                    type_name = ctrl.ControlTypeName or ""
                    auto_id = ctrl.AutomationId or ""

                    # Filter by control type if specified (e.g. ButtonControl, EditControl)
                    if control_type and control_type.lower() not in type_name.lower():
                        pass
                    else:
                        match = False
                        if exact_match:
                            match = (name.lower() == target_lower or auto_id.lower() == target_lower)
                        else:
                            match = (target_lower in name.lower() or target_lower in auto_id.lower())

                        if match:
                            rect = ctrl.BoundingRectangle
                            # Verify valid on-screen rectangle
                            if rect and rect.width() > 2 and rect.height() > 2:
                                found_control = ctrl
                                found_rect = rect
                                break

                    # Append children for deep search
                    children = ctrl.GetChildren()
                    if children:
                        queue.extend(children[:15])  # Cap breadth to stay fast
                except Exception:
                    continue

            if found_control and found_rect:
                l, t, r, b = found_rect.left, found_rect.top, found_rect.right, found_rect.bottom
                center_x = (l + r) // 2
                center_y = (t + b) // 2

                x_norm = max(0, min(1000, int((center_x / max(1, self.screen_width)) * 1000)))
                y_norm = max(0, min(1000, int((center_y / max(1, self.screen_height)) * 1000)))

                return {
                    "found": True,
                    "name": found_control.Name,
                    "control_type": found_control.ControlTypeName,
                    "automation_id": found_control.AutomationId,
                    "rect": {"left": l, "top": t, "right": r, "bottom": b, "width": r - l, "height": b - t},
                    "coordinates": {"x": center_x, "y": center_y},
                    "normalized": {"x_norm": x_norm, "y_norm": y_norm},
                }

            return {
                "found": False,
                "message": f"Element matching '{target_name_or_text}' was not found on screen.",
            }
        except Exception as exc:
            logger.error(f"Error in find_element: {exc}")
            return {"found": False, "error": str(exc)}

    def list_interactive_elements(
        self,
        *,
        max_elements: int = 40,
        window_title: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Inspects the active window and returns all visible interactive controls
        (Buttons, Edits, Menus, Links, Checkboxes, Tabs) with their names and coordinates.
        """
        if not UIAUTOMATION_AVAILABLE:
            return []

        elements: list[dict[str, Any]] = []

        try:
            if window_title:
                root = auto.WindowControl(searchDepth=2, SubName=window_title)
            else:
                root = auto.GetForegroundControl() or auto.GetRootControl()

            if not root or not root.Exists(0, 0):
                root = auto.GetRootControl()

            queue = list(root.GetChildren())
            visited = 0

            interactive_types = {
                "ButtonControl", "EditControl", "MenuItemControl", "HyperlinkControl",
                "CheckBoxControl", "RadioButtonControl", "ComboBoxControl", "TabItemControl",
                "ListItemControl", "TreeItemControl",
            }

            while queue and len(elements) < max_elements and visited < 300:
                ctrl = queue.pop(0)
                visited += 1

                try:
                    type_name = ctrl.ControlTypeName or ""
                    name = (ctrl.Name or "").strip()
                    rect = ctrl.BoundingRectangle

                    if type_name in interactive_types and name and rect and rect.width() > 5 and rect.height() > 5:
                        l, t, r, b = rect.left, rect.top, rect.right, rect.bottom
                        center_x = (l + r) // 2
                        center_y = (t + b) // 2

                        elements.append({
                            "name": name,
                            "type": type_name.replace("Control", ""),
                            "automation_id": ctrl.AutomationId or "",
                            "x": center_x,
                            "y": center_y,
                            "width": r - l,
                            "height": b - t,
                        })

                    children = ctrl.GetChildren()
                    if children:
                        queue.extend(children[:10])
                except Exception:
                    continue

        except Exception as exc:
            logger.error(f"Error listing interactive elements: {exc}")

        return elements

    def click_element_by_name(
        self,
        target_name_or_text: str,
        *,
        control_type: str | None = None,
    ) -> dict[str, Any]:
        """Finds an element and clicks it directly using native Windows input."""
        res = self.find_element(target_name_or_text, control_type=control_type)
        if not res.get("found"):
            return res

        coords = res["coordinates"]
        x, y = coords["x"], coords["y"]

        if PYAUTOGUI_AVAILABLE:
            try:
                pyautogui.click(x, y)
                return {
                    "success": True,
                    "action": "click",
                    "element": res["name"],
                    "coordinates": coords,
                }
            except Exception as exc:
                return {"success": False, "error": f"Click failed: {exc}"}

        return {
            "success": True,
            "action": "coordinates_resolved",
            "element": res["name"],
            "coordinates": coords,
        }

    def type_into_element(
        self,
        target_name_or_text: str,
        text_to_type: str,
        *,
        press_enter: bool = False,
    ) -> dict[str, Any]:
        """Finds an input/edit field, clicks into it, and types text."""
        res = self.find_element(target_name_or_text, control_type="Edit")
        if not res.get("found"):
            # Try without strict Edit control filter
            res = self.find_element(target_name_or_text)
            if not res.get("found"):
                return res

        coords = res["coordinates"]
        x, y = coords["x"], coords["y"]

        if PYAUTOGUI_AVAILABLE:
            try:
                pyautogui.click(x, y)
                pyautogui.sleep(0.15)
                pyautogui.write(text_to_type, interval=0.02)
                if press_enter:
                    pyautogui.press("enter")
                return {
                    "success": True,
                    "action": "type_text",
                    "element": res["name"],
                    "typed_length": len(text_to_type),
                    "coordinates": coords,
                }
            except Exception as exc:
                return {"success": False, "error": f"Type text failed: {exc}"}

        return {
            "success": True,
            "action": "coordinates_resolved",
            "element": res["name"],
            "coordinates": coords,
        }


# Singleton instance
native_ui_agent = NativeUIAgent()

