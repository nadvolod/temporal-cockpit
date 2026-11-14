package io.temporal.cockpit;

import java.util.List;

/** Every Industry the Worker runs. */
public final class Industries {
    private Industries() {
    }

    public static List<Industry> load() {
        return List.of(io.temporal.cockpit.ecommerce.Ecommerce.INDUSTRY,
                io.temporal.cockpit.finance.Finance.INDUSTRY,
                io.temporal.cockpit.travel.Travel.INDUSTRY);
    }
}
