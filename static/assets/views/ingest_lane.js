window.WalsegIngestLane = {
  name: "WalsegIngestLane",
  props: { volumes: Array, selectedVol: String, lastJob: Object },
  emits: ["ingested"],
  data() { return { sourceName: "", strictCrc: true, busy: false, message: "", errorMessage: "" }; },
  methods: {
    async submit(ev) {
      const file = this.$refs.file.files[0];
      if (!file) { this.message = "请选择段文件"; return; }
      const fd = new FormData();
      fd.append("vol_key", this.selectedVol);
      fd.append("source_name", this.sourceName || file.name);
      fd.append("strict_crc", this.strictCrc ? "true" : "false");
      fd.append("file", file);
      this.busy = true;
      this.message = "";
      this.errorMessage = "";
      try {
        const res = await fetch("/api/ingest/upload", { method: "POST", body: fd, credentials: "include" });
        const data = await res.json();
        if (!data.ok) { this.errorMessage = data.message || "投喂失败"; return; }
        this.message = "作业 " + data.outcome.job_key + " 完成";
        this.$emit("ingested", data.outcome);
      } catch (err) {
        this.errorMessage = String(err);
      } finally { this.busy = false; }
    }
  },
  template: `
  <section class="panel">
    <h2>字节投喂</h2>
    <p class="muted">仅接受页长整数倍的原始段；CRC 严检开启时畸形页进入隔离廊。压缩标志撒谎页按 walseg-09 路径甲当场拒收。</p>
    <div class="form-row">
      <label>源名<input v-model="sourceName" placeholder="如 seg-demo-a"/></label>
      <label>严检 CRC<input type="checkbox" v-model="strictCrc"/></label>
      <label>段文件<input type="file" ref="file"/></label>
      <button class="btn" :disabled="busy" @click="submit">开始投喂</button>
    </div>
    <p v-if="message" class="muted">{{ message }}</p>
    <p v-if="errorMessage" class="tag-bad">{{ errorMessage }}</p>
    <div v-if="lastJob" class="muted">最近：{{ lastJob.job_key }} · 好页 {{ lastJob.good_pages }} / 坏页 {{ lastJob.bad_pages }}</div>
    <div v-if="lastJob && lastJob.compress_lie_pages" class="lie-box">
      <strong class="tag-bad">压缩标志失实拒译 {{ lastJob.compress_lie_pages }} 页</strong>
      <span class="muted">（本卷标志失实拒译累计 {{ lastJob.compress_lie_total }}；正式段卷零增，未留存原始载荷副本）</span>
      <div class="muted" style="margin-top:4px">{{ lastJob.remediation }}</div>
    </div>
    <ul class="muted" style="margin-top:10px;padding-left:18px">
      <li>段文件须为 512 字节整数倍，否则上传直接被拒。</li>
      <li>严检 CRC 开启时单页校验失败会记入隔离廊。</li>
      <li>配额按好页递增，超限时段卷将拒绝新投喂。</li>
      <li>WS-CMP-09 样本（压缩位=1、载荷实为明文）会被 COMPRESS_LIE 当场拒收；源端清除压缩位重传即可正常入账。</li>
    </ul>
  </section>`
};
