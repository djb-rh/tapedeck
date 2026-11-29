#include "jobs.h"
#include <LittleFS.h>
#include "settings.h"

JobStore jobs;

struct Lock {
  SemaphoreHandle_t m;
  explicit Lock(SemaphoreHandle_t mm) : m(mm) { xSemaphoreTakeRecursive(m, portMAX_DELAY); }
  ~Lock() { xSemaphoreGiveRecursive(m); }
};

String JobStore::path(uint32_t id) {
  char b[32];
  snprintf(b, sizeof b, "/hist/%06lu.tdj", (unsigned long)id);
  return b;
}

bool JobStore::inspect(const char* p, JobEntry& e, String& err) {
  File f = LittleFS.open(p, "r");
  if (!f) { err = "cannot open job file"; return false; }
  uint8_t h[tdj::kHeaderSize];
  size_t size = f.size();
  if (f.read(h, sizeof h) != sizeof h || !tdj::read_header(h, e.hdr)) { err = "not a TDJ1 job or bad header"; return false; }
  uint32_t off = tdj::kHeaderSize;
  e.total_cols = 0; e.max_height = 0;
  for (int i = 0; i < e.hdr.pages; ++i) {
    uint8_t ph[4];
    tdj::PageInfo pi;
    if (!f.seek(off) || f.read(ph, 4) != 4 || !tdj::read_page_header(ph, pi)) {
      err = "page " + String(i + 1) + ": bad page header"; return false;
    }
    off += 4 + pi.bytes();
    if (off > size) { err = "page " + String(i + 1) + ": file truncated"; return false; }
    e.total_cols += pi.width;
    if (pi.height > e.max_height) e.max_height = pi.height;
  }
  e.file_size = size;
  return true;
}

void JobStore::load_index() {
  n_ = 0;
  File d = LittleFS.open("/hist");
  if (!d) return;
  // Collect ids, then sort newest first.
  for (File f = d.openNextFile(); f; f = d.openNextFile()) {
    String name = f.name();
    f.close();
    if (!name.endsWith(".tdj")) continue;
    uint32_t id = strtoul(name.c_str(), nullptr, 10);
    if (!id) continue;
    if (n_ >= cap_) break;
    JobEntry e;
    String err;
    if (!inspect(path(id).c_str(), e, err)) {
      Serial.printf("[jobs] dropping %s: %s\r\n", name.c_str(), err.c_str());
      LittleFS.remove(path(id));
      continue;
    }
    e.id = id;
    strlcpy(e.source, "saved", sizeof e.source);
    list_[n_++] = e;
    if (id >= next_id_) next_id_ = id + 1;
  }
  sort_locked();
}

// Pinned first, then newest first within each group.
void JobStore::sort_locked() {
  auto before = [](const JobEntry& a, const JobEntry& b) {
    if (a.pinned() != b.pinned()) return a.pinned();
    return a.id > b.id;
  };
  for (int i = 1; i < n_; ++i)
    for (int j = i; j > 0 && before(list_[j], list_[j - 1]); --j) std::swap(list_[j], list_[j - 1]);
}

bool JobStore::begin() {
  mu_ = xSemaphoreCreateRecursiveMutex();
  cap_ = 50 + kMaxPinned + 1;  // history_max is at most 50
  list_ = new JobEntry[cap_];
  if (!LittleFS.exists("/hist")) LittleFS.mkdir("/hist");
  if (!LittleFS.exists("/spool")) LittleFS.mkdir("/spool");
  Lock l(mu_);
  load_index();
  prune_locked();
  Serial.printf("[jobs] %d in history, next id %lu\r\n", n_, (unsigned long)next_id_);
  return true;
}

// Unpinned jobs sit at the end of the list, oldest last.
void JobStore::prune_locked() {
  int unpinned = 0;
  for (int i = 0; i < n_; ++i) if (!list_[i].pinned()) ++unpinned;
  while (unpinned > settings.history_max && n_ && !list_[n_ - 1].pinned()) {
    LittleFS.remove(path(list_[n_ - 1].id));
    --n_;
    --unpinned;
  }
}

uint32_t JobStore::add(const char* tmp, const char* source, String& err) {
  JobEntry e;
  if (!inspect(tmp, e, err)) { LittleFS.remove(tmp); return 0; }
  Lock l(mu_);
  e.id = next_id_++;
  strlcpy(e.source, source, sizeof e.source);
  // Stamp the creation time, and drop a pinned flag that came with the upload
  // (pins are set here, never by the uploader).
  bool rewrite = e.hdr.flags & tdj::F_PINNED;
  e.hdr.flags &= ~tdj::F_PINNED;
  if (!e.hdr.created && time(nullptr) > 1600000000) {
    e.hdr.created = (uint32_t)time(nullptr);
    rewrite = true;
  }
  if (rewrite) {
    File f = LittleFS.open(tmp, "r+");
    if (f) {
      uint8_t h[tdj::kHeaderSize];
      tdj::write_header(e.hdr, h);
      f.seek(0);
      f.write(h, sizeof h);
      f.close();
    }
  }
  String dst = path(e.id);
  LittleFS.remove(dst);
  if (!LittleFS.rename(tmp, dst)) { err = "rename failed (flash full?)"; LittleFS.remove(tmp); return 0; }
  // make room (the oldest unpinned job goes), then insert and re-sort
  while (n_ >= cap_ && n_ && !list_[n_ - 1].pinned()) { LittleFS.remove(path(list_[n_ - 1].id)); --n_; }
  if (n_ >= cap_) { err = "history full"; LittleFS.remove(dst); return 0; }
  list_[n_++] = e;
  sort_locked();
  prune_locked();
  return e.id;
}

int JobStore::count() { Lock l(mu_); return n_; }

int JobStore::index_of(uint32_t id) {
  Lock l(mu_);
  for (int i = 0; i < n_; ++i) if (list_[i].id == id) return i;
  return -1;
}

uint32_t JobStore::newest_id() {
  Lock l(mu_);
  uint32_t m = 0;
  for (int i = 0; i < n_; ++i) if (list_[i].id > m) m = list_[i].id;
  return m;
}

int JobStore::pinned_count() {
  Lock l(mu_);
  int k = 0;
  for (int i = 0; i < n_; ++i) if (list_[i].pinned()) ++k;
  return k;
}

bool JobStore::set_pinned(uint32_t id, bool pin, String& err) {
  Lock l(mu_);
  int i = 0;
  while (i < n_ && list_[i].id != id) ++i;
  if (i == n_) { err = "no such job"; return false; }
  JobEntry& e = list_[i];
  if (e.pinned() == pin) return true;
  if (pin && pinned_count() >= kMaxPinned) { err = "at most " + String(kMaxPinned) + " pinned jobs; unpin one first"; return false; }
  tdj::Header h = e.hdr;
  if (pin) h.flags |= tdj::F_PINNED; else h.flags &= ~tdj::F_PINNED;
  File f = LittleFS.open(path(id), "r+");
  if (!f) { err = "cannot open job file"; return false; }
  uint8_t b[tdj::kHeaderSize];
  tdj::write_header(h, b);
  bool ok = f.seek(0) && f.write(b, sizeof b) == sizeof b;
  f.close();
  if (!ok) { err = "cannot rewrite job file"; return false; }
  e.hdr = h;
  sort_locked();
  // No prune here: an old job that was just unpinned stays until the next
  // new job pushes it off, rather than vanishing under the user's click.
  return true;
}

bool JobStore::at(int i, JobEntry& out) {
  Lock l(mu_);
  if (i < 0 || i >= n_) return false;
  out = list_[i];
  return true;
}

bool JobStore::find(uint32_t id, JobEntry& out) {
  Lock l(mu_);
  for (int i = 0; i < n_; ++i) if (list_[i].id == id) { out = list_[i]; return true; }
  return false;
}

bool JobStore::remove(uint32_t id) {
  Lock l(mu_);
  for (int i = 0; i < n_; ++i) {
    if (list_[i].id != id) continue;
    LittleFS.remove(path(id));
    for (int k = i; k + 1 < n_; ++k) list_[k] = list_[k + 1];
    --n_;
    return true;
  }
  return false;
}

void JobStore::mark_printed(uint32_t id) {
  Lock l(mu_);
  for (int i = 0; i < n_; ++i) if (list_[i].id == id) { list_[i].printed++; return; }
}
