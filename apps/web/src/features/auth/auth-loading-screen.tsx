export type AuthLoadingScreenProps = {
  message?: string;
};

export function AuthLoadingScreen({ message = "正在确认登录状态…" }: AuthLoadingScreenProps) {
  return (
    <div className="grid min-h-screen place-items-center bg-[#f5f7fa] px-6" role="status" aria-live="polite">
      <div className="text-center">
        <span className="mx-auto block h-9 w-9 animate-spin rounded-full border-[3px] border-[#cfe7e5] border-t-[#0d8d88]" aria-hidden="true" />
        <p className="mt-4 text-sm font-medium text-[#42526b]">{message}</p>
      </div>
    </div>
  );
}
