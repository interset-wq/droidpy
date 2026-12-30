import { requireNativeModule } from "expo";

export type CoreStart = { port: number; token: string };

export type IcrawlerNativeModule = {
  startCore(): Promise<CoreStart>;
  shareFile(name: string, mime: string, title: string): Promise<boolean>;
  startForeground(jobId: string, title: string, text: string): Promise<boolean>;
  updateForeground(jobId: string, title: string, text: string): Promise<boolean>;
  stopForeground(): Promise<boolean>;
};

const Icrawler = requireNativeModule<IcrawlerNativeModule>("Icrawler");
export default Icrawler;
