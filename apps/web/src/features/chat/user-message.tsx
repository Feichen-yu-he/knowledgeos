"use client";

import type { ChatMessageViewModel } from "./view-models";

export type UserMessageProps = {
  message: ChatMessageViewModel;
};

export function UserMessage({ message }: UserMessageProps) {
  return (
    <li className="flex justify-end">
      <div className="max-w-[86%] rounded-2xl rounded-br-md bg-[#0d8d88] px-4 py-3 text-sm leading-6 text-white sm:max-w-[70%]">
        {message.content}
      </div>
    </li>
  );
}
