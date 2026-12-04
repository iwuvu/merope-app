import { MeropeFace, type MeropeFaceProps } from "@/face/MeropeFace";
import { cn } from "@/lib/utils";

/** The orb's ring fills about a third of its artboard; the rest is glow and room to jump. */
export const ORB_FILL = 0.34;

/**
 * Lay the face out by the size of the visible orb (`box`), letting the larger canvas (glow, jump) overflow
 * around it without taking layout space or pointer events.
 */
export function FaceSlot({ box, className, ...face }: Omit<MeropeFaceProps, "size"> & { box: number }) {
  const size = Math.round(box / ORB_FILL);
  return (
    <div className={cn("relative shrink-0", className)} style={{ width: box, height: box }}>
      <div className="pointer-events-none absolute" style={{ left: (box - size) / 2, top: (box - size) / 2 }}>
        <MeropeFace size={size} {...face} />
      </div>
    </div>
  );
}
