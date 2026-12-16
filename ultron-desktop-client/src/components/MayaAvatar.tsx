import { UltronAvatar, type UltronAvatarProps } from "./UltronAvatar";

export type MayaAvatarProps = UltronAvatarProps;

/**
 * Legacy compatibility wrapper forwarding to the 2050 ULTRON Neural Core avatar.
 */
export function MayaAvatar(props: MayaAvatarProps) {
  return <UltronAvatar {...props} />;
}

export { UltronAvatar };
