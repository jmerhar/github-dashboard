<!--
  "Show forks": one switch in the header, for every page that lists repositories. Its state is
  this browser's preference, kept by preferences.svelte.ts.
-->
<script lang="ts">
  import { m } from "../paraglide/messages.js";
  import { preferences, setHideForks } from "./preferences.svelte";
</script>

<button
  type="button"
  class="switch-toggle"
  role="switch"
  aria-checked={!preferences.hideForks}
  onclick={() => setHideForks(!preferences.hideForks)}
>
  <span class="track" aria-hidden="true"><span class="thumb"></span></span>
  {m.show_forks()}
</button>
