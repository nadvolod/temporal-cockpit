package io.temporal.tempo;

import java.util.List;

/** Every Industry the Worker runs. */
public final class Industries {
    private Industries() {
    }

    public static List<Industry> load() {
        return List.of(io.temporal.tempo.ecommerce.Ecommerce.INDUSTRY,
                io.temporal.tempo.finance.Finance.INDUSTRY,
                io.temporal.tempo.travel.Travel.INDUSTRY);
    }
}
