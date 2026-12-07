<script lang="ts">
  import { m } from "../paraglide/messages.js";
  import { preferences, setHideForks } from "./preferences.svelte";
</script>

<label class="fork-toggle">
  <input
    type="checkbox"
    checked={preferences.hideForks}
    onchange={(event) => setHideForks(event.currentTarget.checked)}
  />
  {m.hide_forks()}
</label>
