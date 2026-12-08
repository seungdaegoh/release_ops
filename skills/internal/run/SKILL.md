# Internal procedure: run

Choose an eligible plan item, resolve its declared cycle step, apply the appropriate attended or autonomous time rule, and check the AI usage gate before each model call. Start or resume Core work, retain checkpoints, and invoke lifecycle hooks so attached Ops extensions collect product usage and update their own state. Finish the work, update the active item, then present status before its report.
