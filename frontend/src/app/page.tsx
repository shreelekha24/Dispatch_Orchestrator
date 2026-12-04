import { Suspense } from "react";
import ManagerEntry, { LoadingBoard } from "../components/manager";

export default function Home() {
  return <Suspense fallback={<LoadingBoard />}><ManagerEntry /></Suspense>;
}
