window.WalsegSegmentDeck = {
  name: "WalsegSegmentDeck",
  props: { volumes: Array, segments: Array, selectedVol: String },
  emits: ["select-vol"],
  data() { return { board: null, boardError: "" }; },
  watch: {
    selectedVol() { this.loadBoard(); },
    segments() { this.loadBoard(); },
  },
  mounted() { this.loadBoard(); },
  methods: {
    async loadBoard() {
      if (!this.selectedVol) { this.board = null; return; }
      try {
        const res = await fetch("/api/volumes/" + encodeURIComponent(this.selectedVol) + "/board", {
          credentials: "include",
        });
        if (!res.ok) { this.boardError = "看板读取失败"; return; }
        const data = await res.json();
        this.board = data.board || null;
        this.boardError = "";
      } catch (err) {
        this.boardError = String(err);
      }
    },
    statusClass(status) {
      if (status === "formal") return "tag-ok";
      if (status === "mixed") return "tag-warn";
      return "muted";
    },
  },
  template: `
  <section class="panel">
    <h2>段卷与段文件</h2>
    <p class="muted">512 字节页为最小寻址单位；正式段与混收段分开展示。</p>
    <div class="form-row">
      <label>段卷
        <select :value="selectedVol" @change="$emit('select-vol', $event.target.value)">
          <option v-for="v in volumes" :key="v.vol_key" :value="v.vol_key">{{ v.vol_key }} · 分片 {{ v.shard_id }}</option>
        </select>
      </label>
    </div>

    <div v-if="board" class="counter-line">
      <span class="muted">卷账：已用 {{ board.used_pages }} / {{ board.quota_pages }} 页 ·
        段文件 {{ board.segment_count }} · 隔离廊行 {{ board.quarantine_rows }}</span><br/>
      <span class="muted">压缩标志失实拒译计数（walseg-09 路径甲 · 明文对照计数）：</span>
      <span :class="board.compress_lie_rejects ? 'counter-lie' : 'counter-zero'">
        {{ board.compress_lie_rejects || 0 }}
      </span>
      <span class="muted"> —— 撒谎页当场拒收、正式段卷零增、不留载荷副本；源端修正压缩位后重传。</span>
    </div>
    <p v-if="boardError" class="tag-bad">{{ boardError }}</p>

    <table v-if="segments.length" style="margin-top:10px">
      <thead><tr><th>段号</th><th>epoch</th><th>入账页数</th><th>字节</th><th>状态</th><th>路径标签</th></tr></thead>
      <tbody>
        <tr v-for="s in segments" :key="s.seg_no">
          <td>{{ s.seg_no }}</td><td>{{ s.epoch }}</td><td>{{ s.page_count }}</td>
          <td>{{ s.byte_size }}</td>
          <td><span :class="statusClass(s.formal_status)">{{ s.formal_status }}</span></td>
          <td>{{ s.path_label }}</td>
        </tr>
      </tbody>
    </table>
    <p v-else class="muted">该卷尚无正式入账段文件（整批拒收的压缩撒谎作业不会在此产生段行）。</p>
    <p class="muted">页宽固定 512 字节；段号与 epoch 列仅反映最近元数据，不代表回放已完成。</p>
    <p class="muted">混收段 formal_status 为 mixed 时，看板须与隔离廊条目数交叉核对；COMPRESS_LIE 不计入隔离廊留证（路径甲）。</p>
  </section>`
};
