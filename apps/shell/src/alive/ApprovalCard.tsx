import { ShieldCheck } from "lucide-react";
import { Confirmation, ConfirmationAction, ConfirmationActions, ConfirmationRequest, ConfirmationTitle } from "@/components/ai-elements/confirmation";
import type { ApprovalVerdict, EApprovalRequest } from "@/rpc/types";

/** ai-elements Confirmation for `approval.request`: Allow once / Always / Deny. The exact action is one click away. */
export function ApprovalCard({ req, onAnswer }: { req: EApprovalRequest; onAnswer: (v: ApprovalVerdict) => void }) {
  return (
    <Confirmation approval={{ id: req.id }} state="approval-requested" className="rounded-[16px] border-gold/35 bg-[#16140f] px-4 py-3">
      <ConfirmationRequest>
        <div className="flex items-start gap-2.5">
          <ShieldCheck className="mt-0.5 size-4 shrink-0 text-gold" />
          <div className="min-w-0 flex-1">
            <ConfirmationTitle className="block text-[14px] leading-5 font-medium text-core">{req.title}</ConfirmationTitle>
            <p className="mt-1 text-[12px] leading-[18px] break-words text-mist/70">{req.exact}</p>
          </div>
        </div>
      </ConfirmationRequest>
      <ConfirmationActions className="mt-1">
        <ConfirmationAction variant="ghost" className="h-8 rounded-[10px] px-3 text-[13px] text-mist/80" onClick={() => onAnswer("deny")}>
          Deny
        </ConfirmationAction>
        {req.can_always && (
          <ConfirmationAction variant="outline" className="h-8 rounded-[10px] px-3 text-[13px]" onClick={() => onAnswer("always")}>
            Always
          </ConfirmationAction>
        )}
        <ConfirmationAction variant="gold" className="h-8 rounded-[10px] px-3 text-[13px]" autoFocus onClick={() => onAnswer("allow_once")}>
          Allow once
        </ConfirmationAction>
      </ConfirmationActions>
    </Confirmation>
  );
}
