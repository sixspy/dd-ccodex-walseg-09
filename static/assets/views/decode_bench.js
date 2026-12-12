window.WalsegDecodeBench = {
  name: "WalsegDecodeBench",
  props: { faults: Array },
  data() { return { pages: [], busy: false, previewError: "" }; },
  methods: {
    async preview() {
      const file = this.$refs.sample.files[0];
      if (!file) return;
      const fd = new FormData(); fd.append("file", file);
      this.busy = true;
      this.previewError = "";
      try {
        const res = await fetch("/api/decode/preview", { method: "POST", body: fd, credentials: "include" });
        const data = await res.json();
        if (!data.ok) { this.previewError = data.message || "扫页失败"; this.pages = []; return; }
        this.pages = data.pages || [];
      } catch (err) {
        this.previewError = String(err);
        this.pages = [];
      } finally { this.busy = false; }
    },
    liePages() { return this.pages.filter((p) => !p.ok && p.error_code === "COMPRESS_LIE"); },
  },
  template: `
  <section class="panel">
    <h2>解码预览与页型故障表</h2>
    <div class="form-row">
      <label>样本页文件<input type="file" ref="sample"/></label>
      <button class="btn" :disabled="busy" @click="preview">扫页预览</button>
    </div>
    <p v-if="previewError" class="tag-bad">{{ previewError }}</p>
    <p v-if="liePages().length" class="tag-bad" style="display:inline-block;padding:4px 10px;border-radius:6px">
      检出 {{ liePages().length }} 页压缩标志撒谎（COMPRESS_LIE）：标志声称压缩、载荷实为明文，
      解码面判红，禁止展示「解压齐套」绿标。
    </p>
    <div class="grid-two">
      <div>
        <h3 class="muted">扫页结果</h3>
        <div v-for="p in pages" :key="p.index" class="theme-line-2" style="margin-bottom:8px">
          <span :class="p.ok ? 'tag-ok' : 'tag-bad'">#{{ p.index }}</span>
          <span v-if="p.ok && p.compressed" class="tag-ok" style="margin-left:6px">已解压·{{ p.compression_encoding }}</span>
          <span v-if="p.ok"> LSN {{ p.lsn }} · 记录 {{ p.records.length }}</span>
          <template v-else>
            <span class="tag-bad" style="margin-left:6px">{{ p.error_code }}</span>
            <span v-if="p.compress_flag" class="tag-warn" style="margin-left:6px">压缩位=1</span>
            <div class="muted" style="margin-top:2px">{{ p.error_message }}</div>
          </template>
        </div>
        <p v-if="!pages.length" class="muted">尚未扫页。可选用 fixtures/pages/WS-CMP-09.bin 复现压缩标志撒谎。</p>
      </div>
      <div>
        <h3 class="muted">登记故障（walseg-09 已接线）</h3>
        <div class="fault-grid">
          <div v-for="f in faults" :key="f.slug" class="fault-card">
            <strong>{{ f.cut_id }}. {{ f.title }}</strong><br/>
            <span class="muted">页型 0x{{ f.page_type.toString(16) }} · {{ f.wired ? '已接' : '空桩' }}</span>
            <div v-if="f.slug === 'compress_lie' && f.wired" class="tag-ok" style="display:inline-block;margin-top:4px;padding:2px 8px;border-radius:6px">
              路径甲：失实当场拒收·只计数·不留副本
            </div>
          </div>
        </div>
      </div>
    </div>
    <p class="muted">扫页预览不上账，仅供值班对照 TLV 偏移与错误码；压缩标志真实性由解码闸口与投喂管线共用同一判定。</p>
    <p class="muted">页型故障表通过页型登记表发现，与 ribwave 文件名扫描机制不同。</p>
  </section>`
};
