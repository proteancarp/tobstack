import { useOutletContext } from "react-router-dom";

export function useReady(): boolean {
  return useOutletContext<{ ready: boolean }>().ready;
}
