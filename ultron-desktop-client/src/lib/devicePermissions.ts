export interface DevicePermissions {
  view_screen: boolean;
  control: boolean;
  files: boolean;
}

export const DEFAULT_DEVICE_PERMISSIONS: Readonly<DevicePermissions> = Object.freeze({
  view_screen: false,
  control: false,
  files: false,
});

export function createDefaultPermissions(): DevicePermissions {
  return { ...DEFAULT_DEVICE_PERMISSIONS };
}
