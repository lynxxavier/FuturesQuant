export function BrandIcon({ className = 'h-10 w-10' }: { className?: string }) {
  return (
    <img
      src="/icon-512.png"
      alt="FuturesQuant"
      width={48}
      height={48}
      className={className + ' select-none object-contain'}
      draggable={false}
    />
  );
}
